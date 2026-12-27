"""Automated-test hooks (exact contract from the brief). Enabled with EVAL_HOOKS_ENABLED=true.

POST /api/eval/conversations            {"awb", "tms_api_key"} -> {"conversation_id", "messages": [{"text"}]}
POST /api/eval/conversations/{id}/messages {"text"}             -> {"messages": [{"text"}]}
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.agent import engine
from app.config import get_settings
from app.db import Conversation, Event, Message, TmsWrite, session_scope
from app.services import runtime, workers
from app.tms.client import TmsError

log = logging.getLogger("revive.eval")
router = APIRouter()


class StartIn(BaseModel):
    awb: str = Field(min_length=3, max_length=60)
    tms_api_key: str = Field(min_length=6, max_length=200)


class MsgIn(BaseModel):
    text: str = Field(max_length=4000)


def _enabled() -> None:
    if not get_settings().eval_hooks_enabled:
        raise HTTPException(404, "not found")


@router.post("/api/eval/conversations")
async def start(body: StartIn):
    _enabled()
    tid = runtime.ensure_tenant(body.tms_api_key, "eval", "eval")
    client = runtime.tms(tid)
    try:
        ndr = await client.get_ndr_by_awb(body.awb.strip())
    except TmsError as exc:
        raise HTTPException(502, f"TMS unavailable: {exc.code}") from None
    if not ndr:
        raise HTTPException(404, "no NDR for this AWB with this key")
    try:
        shp = await client.get_shipment(body.awb.strip(), deadline_s=20)
    except TmsError:
        shp = None  # proceed; writes are still validated + idempotent
    conv_id, texts = await engine.start_conversation(tid, ndr, is_eval=True, source="eval", shipment=shp)
    return {"conversation_id": conv_id, "messages": [{"text": x} for x in texts]}


@router.post("/api/eval/conversations/{conv_id}/messages")
async def message(conv_id: str, body: MsgIn):
    _enabled()
    with session_scope() as s:
        if s.get(Conversation, conv_id) is None:
            raise HTTPException(404, "unknown conversation")
    texts = await engine.handle_customer_message(conv_id, body.text)
    return {"messages": [{"text": x} for x in texts]}


# ---- extras for our own harness / debugging (not part of the graded contract)
@router.get("/api/eval/conversations/{conv_id}")
async def inspect(conv_id: str):
    _enabled()
    with session_scope() as s:
        c = s.get(Conversation, conv_id)
        if c is None:
            raise HTTPException(404, "unknown conversation")
        msgs = s.scalars(select(Message).where(Message.conversation_id == conv_id).order_by(Message.id)).all()
        writes = s.scalars(select(TmsWrite).where(TmsWrite.conversation_id == conv_id).order_by(TmsWrite.id)).all()
        evs = s.scalars(select(Event).where(Event.conversation_id == conv_id).order_by(Event.id)).all()
        return {
            "conversation_id": c.id, "awb": c.awb, "status": c.status, "outcome": c.outcome, "language": c.language,
            "expecting": c.expecting, "needs_human": c.needs_human, "opted_out": c.opted_out,
            "messages": [{"from": m.sender, "text": m.text} for m in msgs],
            "writes": [{"action": w.action, "status": w.status, "attempts": w.attempts, "replayed": w.replayed}
                       for w in writes],
            "events": [{"type": e.type, "detail": e.detail} for e in evs],
        }


@router.post("/api/eval/conversations/{conv_id}/tick")
async def tick(conv_id: str):
    """Fast-forward the no-reply timers for one conversation (reminder -> voice -> desk)."""
    _enabled()
    return await workers.timers_once(force=True, conv_id=conv_id)
