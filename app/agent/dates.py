"""Re-attempt date rules (IST): today .. today+3, never Sunday, slot cut-offs for same-day."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
SLOTS = ("morning", "afternoon", "evening")
# Slot start hours (IST). Same-day booking needs >= 1h notice before the slot starts.
SLOT_START_HOUR = {"morning": 9, "afternoon": 12, "evening": 16}
SAME_DAY_NOTICE_H = 1
MAX_DAYS_AHEAD = 3


_FROZEN: datetime | None = None


def freeze(dt: datetime | None) -> None:
    """Pin 'now' (eval harness / tests). None restores the real clock."""
    global _FROZEN
    _FROZEN = dt


def now_ist(now: datetime | None = None) -> datetime:
    return (now or _FROZEN or datetime.now(IST)).astimezone(IST)


def today_ist(now: datetime | None = None) -> date:
    return now_ist(now).date()


@dataclass
class DateCheck:
    ok: bool
    reason: str | None = None  # SUNDAY | PAST | TOO_FAR | SLOT_PASSED


def check(d: date, slot: str | None, now: datetime | None = None) -> DateCheck:
    t = today_ist(now)
    if d < t:
        return DateCheck(False, "PAST")
    if d.weekday() == 6:
        return DateCheck(False, "SUNDAY")
    if d > t + timedelta(days=MAX_DAYS_AHEAD):
        return DateCheck(False, "TOO_FAR")
    if d == t and slot and not slot_open_today(slot, now):
        return DateCheck(False, "SLOT_PASSED")
    return DateCheck(True)


def slot_open_today(slot: str, now: datetime | None = None) -> bool:
    return now_ist(now).hour < SLOT_START_HOUR[slot] - SAME_DAY_NOTICE_H


def valid_days(now: datetime | None = None) -> list[date]:
    """Bookable days in the window, earliest first. Today only if some slot is still open."""
    t = today_ist(now)
    out = []
    for i in range(0, MAX_DAYS_AHEAD + 1):
        d = t + timedelta(days=i)
        if d.weekday() == 6:
            continue
        if i == 0 and not any(slot_open_today(s, now) for s in SLOTS):
            continue
        out.append(d)
    return out


def valid_slots(d: date, now: datetime | None = None) -> list[str]:
    if d == today_ist(now):
        return [s for s in SLOTS if slot_open_today(s, now)]
    return list(SLOTS)


def resolve(
    day_offset: int | None = None,
    weekday: int | None = None,
    day_of_month: int | None = None,
    now: datetime | None = None,
) -> date | None:
    """Turn a parsed day reference into a calendar date (may still be invalid; call check())."""
    t = today_ist(now)
    if day_offset is not None:
        return t + timedelta(days=int(day_offset))
    if weekday is not None:
        delta = (int(weekday) - t.weekday()) % 7
        return t + timedelta(days=delta)
    if day_of_month is not None:
        for i in range(0, 32):
            d = t + timedelta(days=i)
            if d.day == int(day_of_month):
                return d
    return None
