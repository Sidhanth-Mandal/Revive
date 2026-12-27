"""Process-wide singletons: TMS client factory, tenant keys, per-conversation locks."""
from __future__ import annotations

import asyncio
from collections import defaultdict

from app.config import get_settings
from app.db import Tenant, session_scope
from app.security import decrypt, encrypt, tenant_id_for_key
from app.tms.client import ClientFactory, TmsClient

_factory: ClientFactory | None = None
_keys: dict[str, str] = {}
_conv_locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
_inflight_writes: set[int] = set()
state: dict[str, object] = {"pilot_tenant_id": None, "started_at": None}


def factory() -> ClientFactory:
    global _factory
    if _factory is None:
        s = get_settings()
        _factory = ClientFactory(s.tms_base_url, s.tms_rate_per_min, s.tms_low_priority_reserve, s.tms_timeout_s)
    return _factory


def set_factory(f: ClientFactory) -> None:
    """Tests / eval harness inject a factory backed by a fake TMS."""
    global _factory
    _factory = f
    _keys.clear()


def ensure_tenant(api_key: str, kind: str, name: str = "") -> str:
    tid = tenant_id_for_key(api_key)
    with session_scope() as s:
        t = s.get(Tenant, tid)
        if t is None:
            s.add(Tenant(id=tid, name=name or kind, kind=kind, api_key_enc=encrypt(api_key)))
    _keys[tid] = api_key
    return tid


def tenant_key(tenant_id: str) -> str:
    key = _keys.get(tenant_id)
    if key:
        return key
    with session_scope() as s:
        t = s.get(Tenant, tenant_id)
        key = decrypt(t.api_key_enc) if t else ""
    if not key:
        raise KeyError(f"no API key for tenant {tenant_id}")
    _keys[tenant_id] = key
    return key


def tms(tenant_id: str) -> TmsClient:
    return factory().client(tenant_id, tenant_key(tenant_id))


def conv_lock(conv_id: str) -> asyncio.Lock:
    return _conv_locks[conv_id]


def inflight_writes() -> set[int]:
    return _inflight_writes
