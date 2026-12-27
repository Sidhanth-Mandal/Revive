"""TMS webhook receiver (ndr.created). Unsigned, so the payload is only a hint: we re-read the NDR
from the TMS with our own key before acting, and polling still catches anything dropped."""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, Request

from app.services import runtime, workers
from app.tms.client import TmsError

log = logging.getLogger("revive.webhook")
router = APIRouter()


def _find_awb(obj: Any, depth: int = 0) -> str | None:
    if depth > 3:
        return None
    if isinstance(obj, dict):
        v = obj.get("awb")
        if isinstance(v, str) and 3 < len(v) < 60:
            return v
        for x in obj.values():
            r = _find_awb(x, depth + 1)
            if r:
                return r
    if isinstance(obj, list):
        for x in obj[:5]:
            r = _find_awb(x, depth + 1)
            if r:
                return r
    return None


async def _process(awb: str) -> None:
    tid = runtime.state.get("pilot_tenant_id")
    if not tid:
        return
    try:
        ndr = await runtime.tms(tid).get_ndr_by_awb(awb, priority="high")
    except TmsError:
        return
    if ndr:
        await workers.ingest(tid, [ndr], "webhook")
        await workers.outreach_once(tid, 5)


@router.post("/webhooks/tms")
async def tms_webhook(request: Request):
    try:
        payload = await request.json()
    except Exception:
        return {"ok": False}
    awb = _find_awb(payload)
    if awb:
        asyncio.create_task(_process(awb))
    return {"ok": True}
