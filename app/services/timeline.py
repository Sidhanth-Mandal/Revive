from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.db import Event


def add(
    s: Session,
    tenant_id: str,
    awb: str,
    type_: str,
    detail: dict[str, Any] | None = None,
    conversation_id: str | None = None,
    actor: str = "system",
) -> Event:
    ev = Event(tenant_id=tenant_id, awb=awb, conversation_id=conversation_id, type=type_, detail=detail or {}, actor=actor)
    s.add(ev)
    return ev
