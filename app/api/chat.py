"""Customer side of the WhatsApp-style web chat (simulated channel). Access by unguessable token."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.agent import brands, engine
from app.db import Conversation, Message, Ndr, aware, session_scope
from app.services import voice_tts

router = APIRouter()


class MsgIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


class KeyIn(BaseModel):
    digit: str = Field(pattern=r"^[0-9*#]$")


def _conv_by_token(s, token: str) -> Conversation:
    c = s.scalars(select(Conversation).where(Conversation.chat_token == token)).first()
    if c is None:
        raise HTTPException(404, "chat not found")
    return c


@router.get("/api/chat/{token}")
def get_chat(token: str, after: int = 0):
    with session_scope() as s:
        c = _conv_by_token(s, token)
        n = s.get(Ndr, c.ndr_pk)
        msgs = s.scalars(
            select(Message).where(Message.conversation_id == c.id, Message.id > after).order_by(Message.id)
        ).all()
        voice = (c.counters or {}).get("voice") or {}
        return {
            "brand": brands.get(n.brand).label, "item": n.item_name, "language": c.language, "status": c.status,
            "first_name": (n.customer_name or "").split(" ")[0], "mode": c.mode, "opted_out": c.opted_out,
            "voice": {"status": voice.get("status"), "step": voice.get("step")},
            "messages": [
                {"id": m.id, "dir": m.direction, "sender": m.sender, "text": m.text, "kind": m.kind,
                 "at": aware(m.created_at).isoformat()}
                for m in msgs
            ],
        }


@router.post("/api/chat/{token}/messages")
async def post_message(token: str, body: MsgIn):
    with session_scope() as s:
        cid = _conv_by_token(s, token).id
    replies = await engine.handle_customer_message(cid, body.text.strip())
    return {"messages": [{"text": x} for x in replies]}


@router.post("/api/chat/{token}/voice/key")
async def voice_key(token: str, body: KeyIn):
    with session_scope() as s:
        cid = _conv_by_token(s, token).id
    return await engine.voice_key(cid, body.digit)


@router.get("/api/chat/{token}/voice/audio/{msg_id}")
async def voice_audio(token: str, msg_id: int):
    with session_scope() as s:
        c = _conv_by_token(s, token)
        m = s.get(Message, msg_id)
        if m is None or m.conversation_id != c.id or m.kind not in ("voice_call", "voice_prompt"):
            raise HTTPException(404, "no audio")
        text, lang = m.text, m.lang or c.language
    audio = await voice_tts.synth(text, lang)
    if audio is None:
        raise HTTPException(503, "tts unavailable")
    return Response(audio, media_type="audio/mpeg", headers={"Cache-Control": "private, max-age=86400"})
