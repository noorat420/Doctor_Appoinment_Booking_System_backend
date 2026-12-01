"""Bulk slot generation — pure function, no DB access.

Rules (the frontend preview in task 8.3 must mirror these exactly):
- Dates: start_date..end_date inclusive, at most 90 days, start_date not before clinic today.
- weekdays: Python convention, 0 = Monday ... 6 = Sunday (NOT JavaScript's getDay()).
- Slots run from start_time in steps of `interval` minutes; a slot is kept only if it ends
  by end_time.
- Break (optional, both ends required): a slot overlapping [break_start, break_end) is
  dropped and generation resumes exactly at break_end.
- Today's slots that don't start strictly after `now` are dropped.
- At most 1000 slots per request.
"""
from datetime import date, datetime, time, timedelta

from utils.validation import ValidationError

ALLOWED_INTERVALS = (15, 20, 30, 45, 60)
MAX_RANGE_DAYS = 90
MAX_SLOTS = 1000

Slot = tuple[date, time, time]


def _minutes(t: time) -> int:
    return t.hour * 60 + t.minute


def _time(minutes: int) -> time:
    return time(minutes // 60, minutes % 60)


def day_slots(start_time: time, end_time: time, interval: int,
              break_start: time | None = None, break_end: time | None = None) -> list[tuple[time, time]]:
    """(start, end) pairs for one working day, ignoring dates and 'now'."""
    start, end = _minutes(start_time), _minutes(end_time)
    b_start = _minutes(break_start) if break_start else None
    b_end = _minutes(break_end) if break_end else None

    out = []
    cursor = start
    while cursor + interval <= end:
        slot_end = cursor + interval
        if b_start is not None and cursor < b_end and slot_end > b_start:
            cursor = max(cursor, b_end)
            continue
        out.append((_time(cursor), _time(slot_end)))
        cursor = slot_end
    return out


def validate(start_date: date, end_date: date, weekdays: list[int], start_time: time, end_time: time,
             interval: int, break_start: time | None, break_end: time | None, today: date) -> None:
    errors: dict[str, str] = {}

    if end_date < start_date:
        errors["end_date"] = "Must be on or after the start date"
    elif (end_date - start_date).days + 1 > MAX_RANGE_DAYS:
        errors["end_date"] = f"Range can be at most {MAX_RANGE_DAYS} days"
    if start_date < today:
        errors["start_date"] = "Cannot be in the past"

    if not weekdays:
        errors["weekdays"] = "Pick at least one weekday"
    elif any(isinstance(d, bool) or not isinstance(d, int) or not 0 <= d <= 6 for d in weekdays):
        errors["weekdays"] = "Weekdays must be numbers 0 (Mon) to 6 (Sun)"

    if interval not in ALLOWED_INTERVALS:
        errors["interval_minutes"] = f"Must be one of {', '.join(map(str, ALLOWED_INTERVALS))}"

    if end_time <= start_time:
        errors["end_time"] = "Must be after the start time"
    elif "interval_minutes" not in errors and _minutes(end_time) - _minutes(start_time) < interval:
        errors["end_time"] = "Working hours must fit at least one slot"

    if (break_start is None) != (break_end is None):
        errors["break_end" if break_start else "break_start"] = "Give both break start and end, or neither"
    elif break_start is not None:
        if break_end <= break_start:
            errors["break_end"] = "Must be after the break start"
        elif break_start < start_time or break_end > end_time:
            errors["break_start"] = "Break must be inside working hours"

    if errors:
        raise ValidationError("Invalid slot settings", errors)


def generate(start_date: date, end_date: date, weekdays: list[int], start_time: time, end_time: time,
             interval: int, break_start: time | None = None, break_end: time | None = None,
             *, now: datetime) -> list[Slot]:
    """`now` is the current clinic-local datetime (aware or naive wall time)."""
    today = now.date()
    validate(start_date, end_date, weekdays, start_time, end_time, interval,
             break_start, break_end, today)

    pattern = day_slots(start_time, end_time, interval, break_start, break_end)
    wanted_days = set(weekdays)
    now_time = now.time().replace(tzinfo=None)

    slots: list[Slot] = []
    day = start_date
    while day <= end_date:
        if day.weekday() in wanted_days:
            for s, e in pattern:
                if day == today and s <= now_time:
                    continue
                slots.append((day, s, e))
                if len(slots) > MAX_SLOTS:
                    raise ValidationError(
                        "Too many slots",
                        {"end_date": f"This would create more than {MAX_SLOTS} slots; shorten the range"},
                    )
        day += timedelta(days=1)
    return slots
