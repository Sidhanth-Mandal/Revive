"""Background loops: NDR poller, outreach, reminder/voice/hand-off timers, write retrier.

Polling is the source of truth (the webhook drops events); the webhook is only a fast path.
All TMS calls from here are low priority so they never starve live conversations.
"""
from __future__ import annotations

import asyncio
import logging
import math
import time
from datetime import timedelta

from sqlalchemy import select

from app.agent import engine
from app.config import get_settings
from app.db import Conversation, Ndr, aware, kv_get, kv_set, session_scope, utcnow
from app.security import decrypt, encrypt
from app.services import runtime, writeback
from app.tms.client import TmsError, create_tenant

log = logging.getLogger("revive.workers")
STATUS: dict[str, object] = {"poll": {}, "outreach": {}, "timers": {}, "retrier": {}}


async def ensure_pilot_tenant() -> str | None:
    s = get_settings()
    key = s.tms_api_key
    if not key:
        with session_scope() as ss:
            enc = kv_get(ss, "pilot_api_key_enc")
        key = decrypt(enc) if enc else ""
    if not key:
        try:
            body = await create_tenant(runtime.factory().http, s.tms_base_url, "revive-pilot")
        except Exception as exc:  # pragma: no cover - network
            log.error("could not create pilot tenant: %s", exc)
            return None
        key = body["api_key"]
        with session_scope() as ss:
            kv_set(ss, "pilot_api_key_enc", encrypt(key))
        log.info("created pilot sandbox tenant %s", body.get("tenant_id"))
    tid = runtime.ensure_tenant(key, "pilot", "Dellivery pilot")
    runtime.state["pilot_tenant_id"] = tid
    return tid


async def register_webhook() -> None:
    s = get_settings()
    tid = runtime.state.get("pilot_tenant_id")
    if not (s.public_base_url and tid):
        return
    try:
        await runtime.tms(tid).register_webhook(s.public_base_url.rstrip("/") + "/webhooks/tms")
        log.info("webhook registered")
    except TmsError as exc:
        log.warning("webhook registration failed: %s", exc.code)


async def ingest(tid: str, items: list[dict], source: str) -> int:
    new = 0
    with session_scope() as s:
        for j in items:
            existing = s.scalars(select(Ndr).where(Ndr.tenant_id == tid, Ndr.ndr_id == j["ndr_id"])).first()
            if existing is None:
                engine.upsert_ndr(s, tid, j, source)
                new += 1
            else:
                existing.tms_status = j.get("status") or "open"
    return new


async def poll_once(tid: str) -> dict:
    s = get_settings()
    client = runtime.tms(tid)
    with session_scope() as ss:
        last_full = kv_get(ss, "poll_last_full", 0)
    full = time.time() - float(last_full or 0) > s.full_resync_every_s
    seen = new = 0
    if full:
        page: int | None = 1
        while page:  # ingest page by page so outreach can start before the sweep ends
            body = await client.list_ndrs("open", page, 50, priority="low")
            data = body.get("data") or []
            seen += len(data)
            new += await ingest(tid, data, "poll")
            page = body.get("next_page")
    else:
        first = await client.list_ndrs("open", 1, 50, priority="low")
        data = first.get("data") or []
        last_page = max(1, math.ceil((first.get("total") or 0) / 50))
        for p in sorted({max(2, last_page - 1), last_page}):
            if p > 1:  # new NDRs are appended at the end of the feed
                body = await client.list_ndrs("open", p, 50, priority="low")
                data += body.get("data") or []
        seen = len(data)
        new = await ingest(tid, data, "poll")
    items = range(seen)
    with session_scope() as ss:
        if full:
            kv_set(ss, "poll_last_full", time.time())
        kv_set(ss, "poll_last", time.time())
    res = {"at": time.time(), "full": full, "seen": len(items), "new": new}
    log.info("poll full=%s seen=%d new=%d", full, len(items), new)
    STATUS["poll"] = res
    return res


async def outreach_once(tid: str, batch: int) -> int:
    s = get_settings()
    cutoff = utcnow() - timedelta(hours=s.outreach_max_age_hours)
    with session_scope() as ss:
        have = select(Conversation.ndr_pk)
        rows = ss.scalars(
            select(Ndr).where(Ndr.tenant_id == tid, Ndr.tms_status == "open", Ndr.id.not_in(have))
            .order_by(Ndr.attempted_at.desc()).limit(batch)
        ).all()
        todo = [(r.awb, r.attempted_at, engine.ndr_json_from_row(r), r.source) for r in rows]
    started = 0
    for awb, attempted, ndr, source in todo:
        if attempted and aware(attempted) < cutoff:
            continue
        try:
            # Fresh shipment read: respects opt-outs / RTOs done elsewhere before we message anyone.
            shp = await runtime.tms(tid).get_shipment(awb, priority="low", deadline_s=60)
        except TmsError as exc:
            log.info("outreach shipment read failed: %s", exc.code)
            continue
        try:
            await engine.start_conversation(tid, ndr, is_eval=False, source=source, shipment=shp)
            started += 1
        except Exception as exc:  # one bad NDR must not stall the queue: park it for the desk
            log.exception("outreach failed for one NDR: %s", type(exc).__name__)
            with session_scope() as ss:
                row = ss.scalars(select(Ndr).where(Ndr.tenant_id == tid, Ndr.awb == awb)).first()
                if row:
                    row.tms_status = "outreach_error"
    STATUS["outreach"] = {"at": time.time(), "started": started}
    return started


async def timers_once(force: bool = False, conv_id: str | None = None) -> dict:
    s = get_settings()
    counts = {"reminders": 0, "voice": 0, "handoffs": 0}
    with session_scope() as ss:
        q = select(Conversation).where(
            Conversation.mode == "bot", Conversation.opted_out.is_(False),
            Conversation.status.in_(("awaiting_reply", "in_progress", "resolved", "handed_off")),
            Conversation.waiting_since.is_not(None),
        )
        if conv_id:
            q = q.where(Conversation.id == conv_id)
        convs = [(c.id, c.waiting_since, c.reminder_at, c.voice_at, c.needs_human, c.status)
                 for c in ss.scalars(q.limit(500)).all()]
    for cid, waiting, reminder_at, voice_at, needs_human, status in convs:
        if status == "resolved" and reminder_at:
            continue
        if reminder_at is None:
            if force or engine.is_due(waiting, s.reminder_after_min):
                counts["reminders"] += bool(await engine.send_reminder(cid))
            continue
        if s.voice_enabled and voice_at is None and status != "resolved":
            if force or engine.is_due(reminder_at, s.voice_after_min):
                counts["voice"] += bool(await engine.place_voice_call(cid))
            continue
        anchor = voice_at or reminder_at
        if not needs_human and status != "resolved" and (force or engine.is_due(anchor, s.handoff_after_min)):
            await engine.hand_to_desk_no_reply(cid)
            counts["handoffs"] += 1
    STATUS["timers"] = {"at": time.time(), **counts}
    return counts


async def retry_once() -> int:
    done = 0
    for wid, res in await writeback.retry_pending():
        if res.status in ("succeeded", "failed"):
            await engine.finalize_write(wid, res)
            done += 1
    STATUS["retrier"] = {"at": time.time(), "finalized": done}
    return done


async def _loop(name: str, fn, interval: float) -> None:
    while True:
        try:
            await fn()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # keep the loop alive
            log.exception("%s loop error: %s", name, type(exc).__name__)
        await asyncio.sleep(interval)


def start_all() -> list[asyncio.Task]:
    s = get_settings()
    tasks = [
        asyncio.create_task(_loop("timers", timers_once, s.timer_tick_s)),
        asyncio.create_task(_loop("retrier", retry_once, 30)),
    ]
    tid = runtime.state.get("pilot_tenant_id")
    if tid:
        tasks.append(asyncio.create_task(_loop("poller", lambda: poll_once(tid), s.poll_interval_s)))
        tasks.append(asyncio.create_task(_loop("outreach", lambda: outreach_once(tid, s.outreach_batch), 15)))
    return tasks
