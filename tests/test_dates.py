from datetime import date, datetime

from app.agent import dates


def test_window_and_sunday():
    # frozen: Monday 28 Dec 2026 07:00 IST
    assert dates.check(date(2026, 12, 28), "evening").ok
    assert dates.check(date(2026, 12, 31), "morning").ok  # today + 3
    assert dates.check(date(2027, 1, 1), "morning").reason == "TOO_FAR"
    assert dates.check(date(2026, 12, 27), "morning").reason == "PAST"
    sunday = datetime(2026, 12, 26, 10, 0, tzinfo=dates.IST)  # Saturday -> Sunday 27 is +1
    assert dates.check(date(2026, 12, 27), "morning", now=sunday).reason == "SUNDAY"


def test_same_day_cutoff():
    late = datetime(2026, 12, 28, 15, 30, tzinfo=dates.IST)
    assert dates.check(date(2026, 12, 28), "morning", now=late).reason == "SLOT_PASSED"
    assert dates.check(date(2026, 12, 28), "evening", now=late).reason == "SLOT_PASSED"
    assert dates.valid_slots(date(2026, 12, 28), now=datetime(2026, 12, 28, 11, 30, tzinfo=dates.IST)) == ["evening"]


def test_valid_days_skip_sunday_and_closed_today():
    sat_night = datetime(2026, 12, 26, 21, 0, tzinfo=dates.IST)
    days = dates.valid_days(now=sat_night)
    assert date(2026, 12, 26) not in days  # all slots gone today
    assert date(2026, 12, 27) not in days  # Sunday
    assert days[0] == date(2026, 12, 28)


def test_resolve_weekday_and_offset():
    assert dates.resolve(day_offset=2) == date(2026, 12, 30)
    assert dates.resolve(weekday=2) == date(2026, 12, 30)  # Wednesday
    assert dates.resolve(weekday=0) == date(2026, 12, 28)  # today is Monday
