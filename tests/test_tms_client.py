import asyncio

import httpx
import pytest

from app.tms.client import TmsClient, TmsError, TmsUnavailable
from app.tms.ratelimit import SlidingWindowLimiter
from evals.fake_tms import FakeTms


def client_for(fake, limit=1000):
    async def nosleep(_):
        return None

    http = httpx.AsyncClient(transport=fake.transport())
    return TmsClient("tms_k", "https://fake", SlidingWindowLimiter(limit), http, sleep=nosleep)


async def test_pagination_reads_everything():
    fake = FakeTms()
    for _ in range(123):
        fake.make_ndr("CUSTOMER_NOT_REACHABLE", "en")
    c = client_for(fake)
    seen = [n async for n in c.iter_ndrs("open")]
    assert len(seen) == 123
    assert len({n["ndr_id"] for n in seen}) == 123
    assert sum(1 for m, p, s in fake.calls if p == "/v1/ndr") == 3


async def test_retries_500_then_succeeds():
    fake = FakeTms(fail_rate=0.5, seed=1)
    n = fake.make_ndr("CUSTOMER_NOT_REACHABLE", "en")
    c = client_for(fake)
    shp = await c.get_shipment(n["awb"])
    assert shp["awb"] == n["awb"]


async def test_lost_write_response_is_replayed_not_reapplied():
    fake = FakeTms(lost_rate=1.0)  # every successful write loses its response
    n = fake.make_ndr("CUSTOMER_NOT_REACHABLE", "en")
    c = client_for(fake)
    fake_lost_once = {"n": 0}
    orig = fake.handler

    def handler(req):  # lose only the first response, then behave
        if req.method == "POST" and fake_lost_once["n"] == 0:
            fake_lost_once["n"] += 1
            return orig(req)
        fake.lost_rate = 0.0
        return orig(req)

    c.http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    r = await c.write("reattempt", n["awb"], {"date": "2026-12-29", "slot": "evening"}, "k-1")
    assert r.replayed is True and r.attempts == 2
    assert fake.count_events(n["awb"], "REATTEMPT_SCHEDULED") == 1


async def test_429_honours_retry_after():
    fake = FakeTms(rate_limit=2)
    n = fake.make_ndr("CUSTOMER_NOT_REACHABLE", "en")
    sleeps = []

    async def rec(s):
        sleeps.append(s)
        await asyncio.sleep(0)

    lim = SlidingWindowLimiter(1000)
    c = TmsClient("tms_k", "https://fake", lim, httpx.AsyncClient(transport=fake.transport()), sleep=rec)
    for _ in range(2):
        await c.get_shipment(n["awb"])
    assert lim.available() > 0
    with pytest.raises(TmsUnavailable):
        await c.get_shipment(n["awb"], deadline_s=0.5)  # server keeps saying 429 inside a tiny deadline
    assert fake.calls[-1][2] == 429


async def test_business_errors_are_not_retried():
    fake = FakeTms()
    n = fake.make_ndr("CUSTOMER_NOT_REACHABLE", "en")
    c = client_for(fake)
    with pytest.raises(TmsError) as e:
        await c.write("reattempt", n["awb"], {"date": "2027-01-03", "slot": "evening"}, "k-sun")  # a Sunday
    assert e.value.code in ("SUNDAY", "BAD_DATE") and not e.value.retryable
    assert sum(1 for m, p, s in fake.calls if m == "POST") == 1


async def test_writes_require_idempotency_key():
    c = client_for(FakeTms())
    with pytest.raises(ValueError):
        await c.request("POST", "/v1/shipments/X/rto", json={})


async def test_limiter_reserves_tokens_for_high_priority():
    lim = SlidingWindowLimiter(5, reserve=2)
    for _ in range(3):
        assert await lim.acquire("low", max_wait_s=0)
    assert not await lim.acquire("low", max_wait_s=0)  # low priority can't use the reserve
    assert await lim.acquire("high", max_wait_s=0)
