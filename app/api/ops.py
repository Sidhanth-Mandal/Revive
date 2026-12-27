"""Ops console API (desk login required)."""
from __future__ import annotations

import asyncio
import json
import logging
import random
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select

from app.agent import brands, dates, engine
from app.config import ROOT, get_settings
from app.db import Conversation, Event, LlmCall, Message, Ndr, Tenant, TmsWrite, aware, session_scope
from app.security import decrypt
from app.services import metrics, runtime, timeline, workers
from app.tms.client import STATS, TmsError

from .auth import Agent

log = logging.getLogger("revive.ops")
router = APIRouter(prefix="/api/ops")


def _iso(dt):
    return aware(dt).isoformat() if dt else None


def _scope_filters(source: str) -> list:
    if source == "pilot":
        return [Conversation.is_eval.is_(False)]
    if source == "eval":
        return [Conversation.is_eval.is_(True)]
    return []


@router.get("/metrics")
def get_metrics(source: str = "pilot", agent: str = Agent):
    with session_scope() as s:
        m = metrics.compute(s, _scope_filters(source))
        m["source"] = source
        return m


@router.get("/conversations")
def list_conversations(
    agent: str = Agent,
    source: str = "pilot",
    status: str | None = None,
    reason: str | None = None,
    brand: str | None = None,
    language: str | None = None,
    outcome: str | None = None,
    needs_human: bool | None = None,
    mode: str | None = None,
    q: str | None = None,
    limit: int = Query(60, le=200),
    offset: int = 0,
):
    with session_scope() as s:
        stmt = select(Conversation, Ndr).join(Ndr, Ndr.id == Conversation.ndr_pk)
        for f in _scope_filters(source):
            stmt = stmt.where(f)
        if status:
            stmt = stmt.where(Conversation.status == status)
        if reason:
            stmt = stmt.where(Ndr.reason_code == reason)
        if brand:
            stmt = stmt.where(Ndr.brand == brand)
        if language:
            stmt = stmt.where(Conversation.language == language)
        if outcome:
            stmt = stmt.where(Conversation.outcome == outcome)
        if needs_human is not None:
            stmt = stmt.where(Conversation.needs_human.is_(needs_human))
        if mode:
            stmt = stmt.where(Conversation.mode == mode)
        if q:
            like = f"%{q.strip()}%"
            stmt = stmt.where(or_(Conversation.awb.ilike(like), Ndr.customer_name.ilike(like), Conversation.id == q))
        total = s.scalar(select(func.count()).select_from(stmt.subquery()))
        rows = s.execute(stmt.order_by(Conversation.updated_at.desc()).limit(limit).offset(offset)).all()
        ids = [c.id for c, _ in rows]
        last: dict[str, Message] = {}
        if ids:
            sub = select(Message.conversation_id, func.max(Message.id).label("mid")).where(
                Message.conversation_id.in_(ids)).group_by(Message.conversation_id).subquery()
            for m in s.scalars(select(Message).join(sub, Message.id == sub.c.mid)).all():
                last[m.conversation_id] = m
        items = []
        for c, n in rows:
            lm = last.get(c.id)
            items.append({
                "id": c.id, "awb": c.awb, "brand": n.brand, "reason": n.reason_code, "language": c.language,
                "status": c.status, "outcome": c.outcome, "needs_human": c.needs_human, "mode": c.mode,
                "handoff_reason": c.handoff_reason, "customer": (n.customer_name or "").split(" ")[0],
                "city": n.city, "is_eval": c.is_eval, "updated_at": _iso(c.updated_at),
                "last": {"sender": lm.sender, "text": lm.text[:140]} if lm else None,
            })
        return {"total": total, "items": items}


@router.get("/conversations/{conv_id}")
def conversation_detail(conv_id: str, agent: str = Agent):
    with session_scope() as s:
        c = s.get(Conversation, conv_id)
        if c is None:
            raise HTTPException(404, "not found")
        n = s.get(Ndr, c.ndr_pk)
        msgs = s.scalars(select(Message).where(Message.conversation_id == conv_id).order_by(Message.id)).all()
        evs = s.scalars(select(Event).where(Event.tenant_id == c.tenant_id, Event.awb == c.awb).order_by(Event.id)).all()
        writes = s.scalars(select(TmsWrite).where(TmsWrite.tenant_id == c.tenant_id, TmsWrite.awb == c.awb)
                           .order_by(TmsWrite.id)).all()
        llm = s.scalars(select(LlmCall).where(LlmCall.conversation_id == conv_id).order_by(LlmCall.id)).all()
        b = brands.get(n.brand)
        return {
            "id": c.id, "awb": c.awb, "status": c.status, "outcome": c.outcome, "outcomes": c.outcomes,
            "language": c.language, "mode": c.mode, "needs_human": c.needs_human, "handoff_reason": c.handoff_reason,
            "opted_out": c.opted_out, "expecting": c.expecting, "draft": c.draft, "is_eval": c.is_eval,
            "chat_url": f"/c/{c.chat_token}",
            "times": {"created": _iso(c.created_at), "first_contact": _iso(c.first_contact_at),
                      "last_customer": _iso(c.last_customer_at), "reminder": _iso(c.reminder_at),
                      "voice": _iso(c.voice_at), "resolved": _iso(c.resolved_at), "closed": _iso(c.closed_at)},
            "ndr": {"ndr_id": n.ndr_id, "brand": n.brand, "reason": n.reason_code, "remark": n.courier_remark,
                    "attempt_no": n.attempt_no, "attempted_at": _iso(n.attempted_at), "payment_mode": n.payment_mode,
                    "cod_amount": n.cod_amount, "customer": n.customer_name,
                    "phone_masked": f"XXXXXX{n.phone_last4}" if n.phone_last4 else "",
                    "preferred_language": n.preferred_language, "address": {"line1": n.line1, "city": n.city,
                                                                            "pincode": n.pincode},
                    "item": n.item_name, "source": n.source},
            "brand_config": b.__dict__,
            "messages": [{"id": m.id, "dir": m.direction, "sender": m.sender, "text": m.text, "kind": m.kind,
                          "lang": m.lang, "at": _iso(m.created_at)} for m in msgs],
            "events": [{"id": e.id, "type": e.type, "detail": e.detail, "actor": e.actor, "at": _iso(e.created_at)}
                       for e in evs],
            "writes": [{"id": w.id, "action": w.action, "payload": _safe_payload(w.action, w.payload),
                        "status": w.status, "attempts": w.attempts, "replayed": w.replayed,
                        "idem_key": w.idem_key, "error_code": w.error_code, "actor": w.actor,
                        "at": _iso(w.created_at), "done": _iso(w.completed_at)} for w in writes],
            "llm_calls": [{"id": x.id, "masked_input": x.masked_input, "output": x.output, "ok": x.ok,
                           "error": x.error, "tokens": [x.input_tokens, x.output_tokens], "cost_inr": x.cost_inr,
                           "latency_ms": x.latency_ms} for x in llm],
            "valid_days": [{"date": d.isoformat(), "label": d.strftime("%a %d %b"),
                            "slots": dates.valid_slots(d)} for d in dates.valid_days()],
        }


def _safe_payload(action: str, p: dict) -> dict:
    return p


@router.post("/conversations/{conv_id}/reveal-phone")
def reveal_phone(conv_id: str, agent: str = Agent):
    with session_scope() as s:
        c = s.get(Conversation, conv_id)
        if c is None:
            raise HTTPException(404, "not found")
        n = s.get(Ndr, c.ndr_pk)
        timeline.add(s, c.tenant_id, c.awb, "phone_revealed", {"agent": agent}, conv_id, actor=agent)
        return {"phone": decrypt(n.phone_enc)}


@router.get("/conversations/{conv_id}/tms")
async def tms_live(conv_id: str, agent: str = Agent):
    with session_scope() as s:
        c = s.get(Conversation, conv_id)
        if c is None:
            raise HTTPException(404, "not found")
        tid, awb = c.tenant_id, c.awb
    try:
        return await runtime.tms(tid).get_shipment(awb, deadline_s=20)
    except TmsError as exc:
        raise HTTPException(502, f"TMS: {exc.code}") from None


@router.post("/conversations/{conv_id}/takeover")
async def takeover(conv_id: str, agent: str = Agent):
    await engine.set_mode(conv_id, "human", agent)
    return {"ok": True}


@router.post("/conversations/{conv_id}/handback")
async def handback(conv_id: str, agent: str = Agent):
    await engine.set_mode(conv_id, "bot", agent)
    return {"ok": True}


class AgentMsg(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


@router.post("/conversations/{conv_id}/messages")
async def agent_message(conv_id: str, body: AgentMsg, agent: str = Agent):
    with session_scope() as s:
        c = s.get(Conversation, conv_id)
        if c is None:
            raise HTTPException(404, "not found")
        if c.mode != "human":
            raise HTTPException(409, "Take over the conversation before messaging the customer.")
    res = await engine.agent_send(conv_id, body.text.strip(), agent)
    if not res["ok"]:
        raise HTTPException(422, res["error"])
    return res


class ActionIn(BaseModel):
    action: str = Field(pattern="^(reattempt|address|prepaid|rto|opt_out)$")
    date: str | None = None
    slot: str | None = Field(default=None, pattern="^(morning|afternoon|evening)$")
    line1: str | None = Field(default=None, max_length=300)
    landmark: str | None = Field(default=None, max_length=200)
    city: str | None = Field(default=None, max_length=80)
    pincode: str | None = Field(default=None, max_length=10)
    reason: str | None = Field(default=None, max_length=120)


@router.post("/conversations/{conv_id}/actions")
async def desk_action(conv_id: str, body: ActionIn, agent: str = Agent):
    params = body.model_dump(exclude_none=True)
    if body.action == "reattempt" and not (body.date and body.slot):
        raise HTTPException(422, "date and slot required")
    if body.action == "address" and not (body.line1 and body.pincode):
        raise HTTPException(422, "line1 and pincode required")
    res = await engine.agent_action(conv_id, body.action, params, agent)
    if not res.get("ok"):
        raise HTTPException(422, res.get("error", "failed"))
    return res


# ------------------------------------------------------------------ simulation (demo controls)
class SimNdrIn(BaseModel):
    reason_code: str = Field(pattern="^(CUSTOMER_NOT_REACHABLE|ADDRESS_ISSUE|FUTURE_DELIVERY_REQUESTED|"
                                     "CUSTOMER_REFUSED|COD_NOT_READY)$")
    language: str = Field(pattern="^(en|hi|hinglish|ta)$")
    customer_name: str = Field(default="Test Customer", max_length=60)


@router.post("/sim/ndr")
async def sim_ndr(body: SimNdrIn, agent: str = Agent):
    """Create a fresh NDR in the TMS sandbox (pilot key) and start its conversation right away."""
    tid = runtime.state.get("pilot_tenant_id")
    if not tid:
        raise HTTPException(503, "pilot tenant not configured")
    client = runtime.tms(tid)
    try:
        ndr = await client.create_sandbox_ndr(body.reason_code, body.language, body.customer_name)
        shp = await client.get_shipment(ndr["awb"], deadline_s=20)
    except TmsError as exc:
        raise HTTPException(502, f"TMS: {exc.code}") from None
    conv_id, _ = await engine.start_conversation(tid, ndr, is_eval=False, source="console", shipment=shp,
                                                 synthetic=True)
    with session_scope() as s:
        c = s.get(Conversation, conv_id)
        return {"conversation_id": conv_id, "chat_url": f"/c/{c.chat_token}", "awb": ndr["awb"]}


_SIM_RUNS: dict[str, Any] = {}


class SimCustomersIn(BaseModel):
    n: int = Field(default=12, ge=1, le=60)


@router.post("/sim/customers")
async def sim_customers(body: SimCustomersIn, agent: str = Agent):
    """Play sample customers (from sample_conversations.jsonl) against waiting pilot conversations."""
    path = ROOT / "pack" / "sample_conversations.jsonl"
    samples = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]
    with session_scope() as s:
        rows = s.execute(
            select(Conversation.id, Conversation.language, Ndr.reason_code).join(Ndr, Ndr.id == Conversation.ndr_pk)
            .where(Conversation.is_eval.is_(False), Conversation.status == "awaiting_reply",
                   Conversation.mode == "bot").order_by(func.random()).limit(body.n)
        ).all()
    plan = []
    rng = random.Random()
    for cid, lang, reason in rows:
        pool = [x for x in samples if x["reason_code"] == reason and x["language"] == lang and x["customer_turns"]
                and x["gold"]["action"] not in ("opt_out",)] or [
            x for x in samples if x["reason_code"] == reason and x["customer_turns"]]
        if pool:
            plan.append((cid, rng.choice(pool)["customer_turns"]))
    run_id = f"sim{int(time.time())}"
    _SIM_RUNS[run_id] = {"planned": len(plan), "done": 0}

    async def go():
        for cid, turns in plan:
            for turn in turns:
                try:
                    await engine.handle_customer_message(cid, turn)
                except Exception:
                    log.exception("sim turn failed")
                await asyncio.sleep(0.5)
            _SIM_RUNS[run_id]["done"] += 1

    asyncio.create_task(go())
    return {"run_id": run_id, "planned": len(plan)}


@router.get("/sim/runs/{run_id}")
def sim_status(run_id: str, agent: str = Agent):
    return _SIM_RUNS.get(run_id, {})


class TickIn(BaseModel):
    conversation_id: str | None = None


@router.post("/sim/fast-forward")
async def fast_forward(body: TickIn, agent: str = Agent):
    """Pretend the reminder / voice / hand-off timers elapsed (demo of the no-reply path)."""
    return await workers.timers_once(force=True, conv_id=body.conversation_id)


@router.post("/sim/poll")
async def poll_now(agent: str = Agent):
    tid = runtime.state.get("pilot_tenant_id")
    if not tid:
        raise HTTPException(503, "pilot tenant not configured")
    res = await workers.poll_once(tid)
    started = await workers.outreach_once(tid, get_settings().outreach_batch)
    return {**res, "outreach_started": started}


# ------------------------------------------------------------------ config / system
@router.get("/brands")
def get_brands(agent: str = Agent):
    with session_scope() as s:
        seen = [b for (b,) in s.execute(select(Ndr.brand).distinct()).all()]
    raw = brands.load_raw()
    return {"raw": raw, "effective": {b: brands.get(b).__dict__ for b in sorted(set(seen) | set(raw.get("brands", {})))}}


class BrandsIn(BaseModel):
    raw: dict


@router.put("/brands")
def put_brands(body: BrandsIn, agent: str = Agent):
    try:
        brands.save_raw(body.raw)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    return {"ok": True}


@router.get("/eval-reports")
def eval_reports(agent: str = Agent):
    out = []
    for p in sorted((ROOT / "evals" / "reports").glob("report_*.json")) + sorted((ROOT / "evals" / "out").glob("report_*.json")):
        try:
            r = json.loads(p.read_text(encoding="utf-8"))
            r.pop("failures", None)
            out.append(r)
        except Exception:
            continue
    seen, uniq = set(), []
    for r in out:
        if r["tag"] in seen:
            continue
        seen.add(r["tag"])
        uniq.append(r)
    return {"reports": uniq}


@router.get("/system")
def system(agent: str = Agent):
    s = get_settings()
    lim = {}
    with session_scope() as ss:
        tenants = ss.scalars(select(Tenant)).all()
        pending = ss.scalar(select(func.count()).select_from(TmsWrite).where(TmsWrite.status == "pending"))
        for t in tenants:
            lim[t.id] = {"kind": t.kind, "available_tokens": runtime.factory().limiters.get(t.id).available()}
    return {
        "pilot_tenant_id": runtime.state.get("pilot_tenant_id"), "llm_enabled": s.llm_enabled and bool(s.openai_api_key),
        "llm_model": s.llm_model, "eval_hooks_enabled": s.eval_hooks_enabled, "workers_enabled": s.workers_enabled,
        "tms_stats": {"requests": STATS.requests, "retries": STATS.retries, "rate_limited": STATS.rate_limited,
                      "server_errors": STATS.server_errors, "timeouts": STATS.timeouts,
                      "by_status": {str(k): v for k, v in STATS.by_status.items()}},
        "limiters": lim, "pending_writes": pending, "workers": workers.STATUS,
        "timers_min": {"reminder": s.reminder_after_min, "voice": s.voice_after_min, "handoff": s.handoff_after_min},
        "today_ist": dates.now_ist().strftime("%A %d %b %Y %H:%M"),
    }
