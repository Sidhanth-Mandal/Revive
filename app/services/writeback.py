"""Idempotent TMS write-backs (outbox pattern).

1. Dedupe: if the latest successful write of this action for this AWB has the same payload,
   do nothing (a second "yes" never books the courier twice).
2. Persist the Idempotency-Key BEFORE the first HTTP attempt; every retry reuses it, so a
   write whose response was lost is replayed by the TMS rather than applied again.
3. If retries run out, read the shipment back and reconcile: if the TMS already shows the
   effect, mark it done; otherwise leave it pending for the background retrier (same key).
"""
from __future__ import annotations

import hashlib
import json
import logging
import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select

from app.config import get_settings
from app.db import TmsWrite, session_scope, utcnow
from app.services import runtime, timeline
from app.tms.client import TmsError, TmsUnavailable

log = logging.getLogger("revive.writeback")


@dataclass
class WriteResult:
    status: str  # succeeded | already | pending | failed
    write_id: int | None = None
    response: dict[str, Any] = field(default_factory=dict)
    error_code: str | None = None
    replayed: bool = False
    attempts: int = 0


def payload_hash(action: str, payload: dict[str, Any]) -> str:
    canon = json.dumps({"a": action, "p": payload}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canon.encode()).hexdigest()


def _summary(action: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Timeline-safe summary (no full address in the event detail)."""
    if action == "address":
        return {"pincode": payload.get("pincode"), "city": payload.get("city"), "has_landmark": bool(payload.get("landmark"))}
    return dict(payload)


def expected_in_shipment(action: str, payload: dict[str, Any], shp: dict[str, Any]) -> bool:
    if action == "reattempt":
        na = shp.get("next_attempt") or {}
        return na.get("date") == payload.get("date") and na.get("slot") == payload.get("slot")
    if action == "address":
        a = shp.get("address") or {}
        return a.get("line1") == payload.get("line1") and str(a.get("pincode")) == str(payload.get("pincode"))
    if action == "payment_mode":
        return str(shp.get("payment_mode", "")).upper().startswith("PREPAID")
    if action == "rto":
        return shp.get("status") == "RTO_CONFIRMED"
    if action == "opt_out":
        return bool(shp.get("opted_out"))
    return False


async def execute(
    tenant_id: str,
    awb: str,
    action: str,
    payload: dict[str, Any],
    conversation_id: str | None = None,
    actor: str = "bot",
    deadline_s: float | None = None,
) -> WriteResult:
    ph = payload_hash(action, payload)
    with session_scope() as s:
        latest = s.scalars(
            select(TmsWrite)
            .where(TmsWrite.tenant_id == tenant_id, TmsWrite.awb == awb, TmsWrite.action == action)
            .order_by(TmsWrite.id.desc())
            .limit(1)
        ).first()
        if latest and latest.payload_hash == ph and latest.status in ("succeeded", "reconciled"):
            timeline.add(s, tenant_id, awb, "tms_write_deduped", {"action": action, "write_id": latest.id},
                         conversation_id, actor)
            return WriteResult("already", latest.id, latest.response or {}, attempts=latest.attempts)
        if latest and latest.payload_hash == ph and latest.status == "pending":
            row = latest
        else:
            row = TmsWrite(
                tenant_id=tenant_id, awb=awb, conversation_id=conversation_id, action=action, payload=payload,
                payload_hash=ph, idem_key=f"rv-{action}-{uuid.uuid4().hex}", status="pending", actor=actor,
            )
            s.add(row)
            s.flush()
            timeline.add(s, tenant_id, awb, "tms_write_requested",
                         {"action": action, "write_id": row.id, "idem_key": row.idem_key, **_summary(action, payload)},
                         conversation_id, actor)
        write_id = row.id
    return await attempt(write_id, deadline_s=deadline_s)


async def attempt(write_id: int, deadline_s: float | None = None) -> WriteResult:
    """Run (or re-run) one outbox row. Safe to call repeatedly: the key never changes."""
    inflight = runtime.inflight_writes()
    if write_id in inflight:
        return WriteResult("pending", write_id)
    inflight.add(write_id)
    try:
        with session_scope() as s:
            row = s.get(TmsWrite, write_id)
            tenant_id, awb, action, payload, key = row.tenant_id, row.awb, row.action, dict(row.payload), row.idem_key
            conv_id = row.conversation_id
            if row.status in ("succeeded", "reconciled"):
                return WriteResult("succeeded", write_id, row.response or {}, attempts=row.attempts)
        client = runtime.tms(tenant_id)
        deadline = deadline_s or get_settings().tms_write_deadline_s
        try:
            resp = await client.write(action, awb, payload, key, deadline_s=deadline)
        except TmsUnavailable as exc:
            return await _reconcile(write_id, exc)
        except TmsError as exc:
            with session_scope() as s:
                row = s.get(TmsWrite, write_id)
                row.status, row.http_status, row.error_code, row.error = "failed", exc.status, exc.code, exc.message
                row.attempts += 1
                row.completed_at = utcnow()
                timeline.add(s, tenant_id, awb, "tms_write_failed",
                             {"action": action, "write_id": write_id, "status": exc.status, "code": exc.code}, conv_id)
            return WriteResult("failed", write_id, error_code=exc.code, attempts=1)
        with session_scope() as s:
            row = s.get(TmsWrite, write_id)
            row.status, row.http_status, row.replayed = "succeeded", resp.status, resp.replayed
            row.response = resp.body if isinstance(resp.body, dict) else {"body": resp.body}
            row.attempts += resp.attempts
            row.completed_at = utcnow()
            timeline.add(s, tenant_id, awb, "tms_write_succeeded",
                         {"action": action, "write_id": write_id, "attempts": resp.attempts, "replayed": resp.replayed},
                         conv_id)
            return WriteResult("succeeded", write_id, row.response, replayed=resp.replayed, attempts=resp.attempts)
    finally:
        inflight.discard(write_id)


async def _reconcile(write_id: int, exc: TmsError) -> WriteResult:
    with session_scope() as s:
        row = s.get(TmsWrite, write_id)
        tenant_id, awb, action, payload, conv_id = row.tenant_id, row.awb, row.action, dict(row.payload), row.conversation_id
        row.attempts += 1
        row.error_code, row.error = exc.code, exc.message
    try:
        shp = await runtime.tms(tenant_id).get_shipment(awb, priority="high", deadline_s=20)
    except TmsError:
        shp = None
    with session_scope() as s:
        row = s.get(TmsWrite, write_id)
        if shp is not None and expected_in_shipment(action, payload, shp):
            row.status = "reconciled"
            row.response = {k: shp.get(k) for k in ("awb", "status", "next_attempt", "address", "payment_mode", "opted_out")}
            row.completed_at = utcnow()
            timeline.add(s, tenant_id, awb, "tms_write_reconciled",
                         {"action": action, "write_id": write_id, "note": "response lost; TMS shows the change"}, conv_id)
            return WriteResult("succeeded", write_id, row.response)
        timeline.add(s, tenant_id, awb, "tms_write_pending",
                     {"action": action, "write_id": write_id, "code": exc.code, "note": "will retry with same key"},
                     conv_id)
        return WriteResult("pending", write_id, error_code=exc.code)


async def retry_pending(max_rows: int = 10) -> list[tuple[int, WriteResult]]:
    from datetime import timedelta

    cutoff = utcnow() - timedelta(seconds=20)
    with session_scope() as s:
        ids = [
            w.id
            for w in s.scalars(
                select(TmsWrite).where(TmsWrite.status == "pending", TmsWrite.attempts < 30).order_by(TmsWrite.id)
            ).all()
            if (w.created_at.replace(tzinfo=None) if w.created_at.tzinfo else w.created_at) < cutoff.replace(tzinfo=None)
        ][:max_rows]
    out = []
    for wid in ids:
        out.append((wid, await attempt(wid, deadline_s=30)))
    return out
