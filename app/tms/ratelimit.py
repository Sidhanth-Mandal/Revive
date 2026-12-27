"""Per-API-key sliding-window limiter with a priority reserve and 429 cool-down.

The TMS allows 30 requests/min per key and counts reads and writes together, so one limiter
per key is shared by the poller, live conversations and write-backs. Low-priority callers
(poller, outreach) cannot spend the last `reserve` tokens, which keeps headroom for
customer-facing calls.
"""
from __future__ import annotations

import asyncio
import time
from collections import deque


class SlidingWindowLimiter:
    def __init__(self, limit: int, window_s: float = 60.0, reserve: int = 0, clock=time.monotonic):
        self.limit = limit
        self.window_s = window_s
        self.reserve = reserve
        self._clock = clock
        self._stamps: deque[float] = deque()
        self._blocked_until = 0.0
        self._lock = asyncio.Lock()

    def _prune(self, now: float) -> None:
        while self._stamps and now - self._stamps[0] >= self.window_s:
            self._stamps.popleft()

    def penalize(self, retry_after_s: float) -> None:
        """Server said 429: nobody on this key sends until Retry-After elapses."""
        self._blocked_until = max(self._blocked_until, self._clock() + max(retry_after_s, 0.5))

    def available(self) -> int:
        self._prune(self._clock())
        return self.limit - len(self._stamps)

    async def acquire(self, priority: str = "high", max_wait_s: float | None = None) -> bool:
        deadline = None if max_wait_s is None else self._clock() + max_wait_s
        cap = self.limit if priority == "high" else max(1, self.limit - self.reserve)
        while True:
            async with self._lock:
                now = self._clock()
                self._prune(now)
                wait = 0.0
                if now < self._blocked_until:
                    wait = self._blocked_until - now
                elif len(self._stamps) < cap:
                    self._stamps.append(now)
                    return True
                else:
                    wait = self.window_s - (now - self._stamps[0]) + 0.05
            if deadline is not None and self._clock() + wait > deadline:
                return False
            await asyncio.sleep(min(wait, 5.0))


class LimiterRegistry:
    def __init__(self, limit: int, reserve: int):
        self.limit = limit
        self.reserve = reserve
        self._by_key: dict[str, SlidingWindowLimiter] = {}

    def get(self, key_id: str) -> SlidingWindowLimiter:
        lim = self._by_key.get(key_id)
        if lim is None:
            lim = self._by_key[key_id] = SlidingWindowLimiter(self.limit, reserve=self.reserve)
        return lim
