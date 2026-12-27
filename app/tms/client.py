"""Dellivery TMS client.

Handles what the kick-off call warned about:
- 30 req/min per key (shared limiter per key, honours Retry-After on 429)
- random 500s / timeouts (retry with exponential backoff + full jitter)
- pagination (50 per page, follow next_page)
- writes carry an Idempotency-Key so a retry after a lost response is replayed, not re-applied
"""
from __future__ import annotations

import asyncio
import logging
import random
import time
from dataclasses import dataclass, field
from typing import Any, AsyncIterator

import httpx

from app.tms.ratelimit import LimiterRegistry, SlidingWindowLimiter

log = logging.getLogger("revive.tms")

RETRYABLE_STATUS = {500, 502, 503, 504}


class TmsError(Exception):
    def __init__(self, status: int | None, code: str, message: str, retryable: bool = False):
        super().__init__(f"{status} {code}: {message}")
        self.status = status
        self.code = code
        self.message = message
        self.retryable = retryable


class TmsUnavailable(TmsError):
    """Retries exhausted or deadline hit. For writes the outcome is UNKNOWN until reconciled."""


@dataclass
class TmsResponse:
    status: int
    body: Any
    replayed: bool = False
    attempts: int = 1
    latency_ms: int = 0


@dataclass
class CallStats:
    requests: int = 0
    retries: int = 0
    rate_limited: int = 0
    server_errors: int = 0
    timeouts: int = 0
    by_status: dict[int, int] = field(default_factory=dict)


STATS = CallStats()

_PIN_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_PIN_TTL_S = 12 * 3600


class TmsClient:
    def __init__(
        self,
        api_key: str,
        base_url: str,
        limiter: SlidingWindowLimiter,
        http: httpx.AsyncClient,
        timeout_s: float = 10.0,
        sleep=asyncio.sleep,
        rng: random.Random | None = None,
    ):
        self._key = api_key
        self.base_url = base_url.rstrip("/")
        self.limiter = limiter
        self.http = http
        self.timeout_s = timeout_s
        self._sleep = sleep
        self._rng = rng or random.Random()

    # ------------------------------------------------------------------ core
    async def request(
        self,
        method: str,
        path: str,
        *,
        json: Any = None,
        idem_key: str | None = None,
        priority: str = "high",
        deadline_s: float = 30.0,
        max_attempts: int = 7,
    ) -> TmsResponse:
        is_write = method.upper() != "GET"
        if is_write and not idem_key:
            raise ValueError("TMS writes must carry an Idempotency-Key")
        headers = {"Authorization": f"Bearer {self._key}", "Accept": "application/json"}
        if idem_key:
            headers["Idempotency-Key"] = idem_key
        start = time.monotonic()
        last_err: TmsError | None = None
        for attempt in range(1, max_attempts + 1):
            remaining = deadline_s - (time.monotonic() - start)
            if remaining <= 0:
                break
            if not await self.limiter.acquire(priority, max_wait_s=remaining):
                last_err = TmsUnavailable(None, "LOCAL_RATE_BUDGET", "rate budget exhausted before deadline", True)
                break
            STATS.requests += 1
            t0 = time.monotonic()
            try:
                resp = await self.http.request(
                    method, self.base_url + path, json=json, headers=headers, timeout=self.timeout_s
                )
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                STATS.timeouts += 1
                last_err = TmsUnavailable(None, "TRANSPORT", type(exc).__name__, True)
                log.warning("tms %s %s transport error attempt=%d %s", method, path, attempt, type(exc).__name__)
                await self._backoff(attempt, remaining)
                continue
            latency = int((time.monotonic() - t0) * 1000)
            STATS.by_status[resp.status_code] = STATS.by_status.get(resp.status_code, 0) + 1
            if resp.status_code == 429:
                STATS.rate_limited += 1
                retry_after = _float(resp.headers.get("retry-after"), 20.0)
                self.limiter.penalize(retry_after)
                last_err = TmsUnavailable(429, "RATE_LIMITED", f"retry after {retry_after}s", True)
                log.info("tms %s %s 429 retry_after=%.0fs attempt=%d", method, path, retry_after, attempt)
                continue
            if resp.status_code in RETRYABLE_STATUS:
                STATS.server_errors += 1
                code, msg = _err(resp)
                last_err = TmsUnavailable(resp.status_code, code, msg, True)
                log.warning("tms %s %s %d %s attempt=%d", method, path, resp.status_code, code, attempt)
                await self._backoff(attempt, remaining)
                continue
            if resp.status_code >= 400:
                code, msg = _err(resp)
                log.info("tms %s %s %d %s", method, path, resp.status_code, code)
                raise TmsError(resp.status_code, code, msg, retryable=False)
            if attempt > 1:
                STATS.retries += attempt - 1
            replayed = resp.headers.get("idempotent-replay", "").lower() == "true"
            log.info(
                "tms %s %s %d attempt=%d replay=%s %dms", method, path, resp.status_code, attempt, replayed, latency
            )
            body = resp.json() if resp.content else {}
            return TmsResponse(resp.status_code, body, replayed, attempt, latency)
        raise last_err or TmsUnavailable(None, "DEADLINE", "deadline exceeded", True)

    async def _backoff(self, attempt: int, remaining: float) -> None:
        delay = min(8.0, 0.4 * (2 ** (attempt - 1)))
        delay = self._rng.uniform(0.1, delay)
        await self._sleep(max(0.0, min(delay, remaining - 0.1)))

    # ----------------------------------------------------------------- reads
    async def list_ndrs(self, status: str = "open", page: int = 1, per_page: int = 50, priority: str = "low"):
        r = await self.request(
            "GET", f"/v1/ndr?status={status}&page={page}&per_page={per_page}", priority=priority, deadline_s=90
        )
        return r.body

    async def iter_ndrs(
        self, status: str = "open", start_page: int = 1, priority: str = "low"
    ) -> AsyncIterator[dict[str, Any]]:
        page: int | None = start_page
        while page:
            body = await self.list_ndrs(status, page, 50, priority)
            for item in body.get("data") or []:
                yield item
            page = body.get("next_page")

    async def get_ndr_by_awb(self, awb: str, priority: str = "high") -> dict[str, Any] | None:
        r = await self.request("GET", f"/v1/ndr?awb={_seg(awb)}", priority=priority)
        data = r.body.get("data") or []
        return data[0] if data else None

    async def get_shipment(self, awb: str, priority: str = "high", deadline_s: float = 30.0) -> dict[str, Any]:
        r = await self.request("GET", f"/v1/shipments/{_seg(awb)}", priority=priority, deadline_s=deadline_s)
        return r.body

    async def check_pincode(self, pincode: str) -> dict[str, Any]:
        hit = _PIN_CACHE.get(pincode)
        if hit and time.time() - hit[0] < _PIN_TTL_S:
            return hit[1]
        r = await self.request("GET", f"/v1/pincodes/{_seg(pincode)}", priority="high", deadline_s=25)
        _PIN_CACHE[pincode] = (time.time(), r.body)
        return r.body

    # ---------------------------------------------------------------- writes
    async def write(self, action: str, awb: str, payload: dict[str, Any], idem_key: str, deadline_s: float = 45.0):
        path = {
            "reattempt": "reattempt",
            "address": "address",
            "payment_mode": "payment-mode",
            "rto": "rto",
            "opt_out": "opt-out",
        }[action]
        return await self.request(
            "POST", f"/v1/shipments/{_seg(awb)}/{path}", json=payload, idem_key=idem_key, deadline_s=deadline_s
        )

    async def register_webhook(self, url: str) -> dict[str, Any]:
        r = await self.request("POST", "/v1/webhooks", json={"url": url}, idem_key=f"webhook-{url}", priority="low")
        return r.body

    async def create_sandbox_ndr(self, reason_code: str, language: str, customer_name: str) -> dict[str, Any]:
        r = await self.request(
            "POST",
            "/v1/sandbox/ndr",
            json={"reason_code": reason_code, "language": language, "customer_name": customer_name},
            idem_key=f"sandbox-{time.time_ns()}",
            max_attempts=3,
        )
        return r.body


async def create_tenant(http: httpx.AsyncClient, base_url: str, name: str) -> dict[str, Any]:
    for attempt in range(5):
        resp = await http.post(base_url.rstrip("/") + "/v1/sandbox/tenants", json={"name": name}, timeout=20)
        if resp.status_code < 300:
            return resp.json()
        if resp.status_code == 429:
            await asyncio.sleep(_float(resp.headers.get("retry-after"), 20))
        else:
            await asyncio.sleep(1 + attempt)
    raise TmsError(resp.status_code, "TENANT_CREATE_FAILED", resp.text[:200])


class ClientFactory:
    """One shared HTTP pool + one limiter per API key."""

    def __init__(self, base_url: str, rate_per_min: int, reserve: int, timeout_s: float, http=None):
        self.base_url = base_url
        self.timeout_s = timeout_s
        self.http = http or httpx.AsyncClient(limits=httpx.Limits(max_connections=20))
        self.limiters = LimiterRegistry(rate_per_min, reserve)

    def client(self, tenant_id: str, api_key: str) -> TmsClient:
        return TmsClient(api_key, self.base_url, self.limiters.get(tenant_id), self.http, self.timeout_s)

    async def aclose(self) -> None:
        await self.http.aclose()


def _seg(value: str) -> str:
    from urllib.parse import quote

    return quote(str(value), safe="")


def _float(v: str | None, default: float) -> float:
    try:
        return float(v) if v is not None else default
    except ValueError:
        return default


def _err(resp: httpx.Response) -> tuple[str, str]:
    try:
        e = resp.json().get("error") or {}
        return str(e.get("code") or resp.status_code), str(e.get("message") or "")
    except Exception:
        return str(resp.status_code), resp.text[:200]
