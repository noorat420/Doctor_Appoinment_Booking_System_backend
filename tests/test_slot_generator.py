"""4.1 pure slot generator."""
from datetime import date, datetime, time, timedelta

import pytest

from services.slot_generator import day_slots, generate
from utils.validation import ValidationError

NOW = datetime(2030, 6, 15, 12, 0)        # Saturday, clinic-local
MON = date(2030, 6, 17)
FRI = date(2030, 6, 21)
WEEKDAYS = [0, 1, 2, 3, 4]


def gen(start_date=MON, end_date=FRI, weekdays=WEEKDAYS, start=time(9), end=time(17),
        interval=30, break_start=None, break_end=None, now=NOW):
    return generate(start_date, end_date, weekdays, start, end, interval, break_start, break_end, now=now)


def per_day(slots):
    counts = {}
    for d, _, _ in slots:
        counts[d] = counts.get(d, 0) + 1
    return counts


def fields_of(exc_info):
    return set(exc_info.value.fields)


def test_now_is_saturday():
    assert NOW.date().weekday() == 5 and MON.weekday() == 0


def test_spec_example_30_min_with_lunch_break():
    slots = gen(break_start=time(13), break_end=time(14))
    assert set(per_day(slots).values()) == {14}
    assert len(slots) == 70
    times = [(s, e) for d, s, e in slots if d == MON]
    assert times[7] == (time(12, 30), time(13, 0))
    assert times[8] == (time(14, 0), time(14, 30))
    assert times[-1] == (time(16, 30), time(17, 0))


def test_spec_example_20_min_with_lunch_break():
    assert set(per_day(gen(interval=20, break_start=time(13), break_end=time(14))).values()) == {21}


def test_resumes_exactly_at_break_end():
    pattern = day_slots(time(9), time(17), 45, time(13), time(14))
    starts = [s.strftime("%H:%M") for s, _ in pattern]
    assert starts == ["09:00", "09:45", "10:30", "11:15", "12:00", "14:00", "14:45", "15:30", "16:15"]


def test_last_slot_must_fit_in_window():
    assert day_slots(time(9), time(10, 10), 30) == [(time(9), time(9, 30)), (time(9, 30), time(10))]


def test_weekday_filter():
    slots = gen(start_date=MON, end_date=MON + timedelta(days=6), weekdays=[5, 6], interval=60)
    assert set(per_day(slots)) == {date(2030, 6, 22), date(2030, 6, 23)}


def test_weekdays_outside_range_give_nothing():
    assert gen(weekdays=[5, 6]) == []


def test_today_drops_elapsed_and_current_times():
    slots = gen(start_date=NOW.date(), end_date=NOW.date(), weekdays=[5], interval=60)
    assert [s for _, s, _ in slots] == [time(13), time(14), time(15), time(16)]


def test_aware_now_is_accepted():
    from zoneinfo import ZoneInfo
    aware = NOW.replace(tzinfo=ZoneInfo("Asia/Kolkata"))
    assert len(gen(start_date=NOW.date(), end_date=NOW.date(), weekdays=[5], interval=60, now=aware)) == 4


def test_exactly_1000_allowed_more_rejected():
    # 40 slots/day (09:00–19:00 @15) * 25 days = 1000
    ok = gen(start_date=MON, end_date=MON + timedelta(days=24), weekdays=list(range(7)),
             end=time(19), interval=15)
    assert len(ok) == 1000
    with pytest.raises(ValidationError) as e:
        gen(start_date=MON, end_date=MON + timedelta(days=25), weekdays=list(range(7)),
            end=time(19), interval=15)
    assert fields_of(e) == {"end_date"}


@pytest.mark.parametrize("kwargs,field", [
    ({"end_date": MON - timedelta(days=1)}, "end_date"),
    ({"end_date": MON + timedelta(days=90)}, "end_date"),          # 91 days
    ({"start_date": NOW.date() - timedelta(days=1)}, "start_date"),
    ({"weekdays": []}, "weekdays"),
    ({"weekdays": [7]}, "weekdays"),
    ({"weekdays": [True]}, "weekdays"),
    ({"weekdays": ["1"]}, "weekdays"),
    ({"interval": 25}, "interval_minutes"),
    ({"end": time(9)}, "end_time"),
    ({"start": time(9), "end": time(9, 20), "interval": 30}, "end_time"),
    ({"break_start": time(13)}, "break_end"),
    ({"break_end": time(14)}, "break_start"),
    ({"break_start": time(14), "break_end": time(13)}, "break_end"),
    ({"break_start": time(8), "break_end": time(9, 30)}, "break_start"),
    ({"break_start": time(16, 30), "break_end": time(17, 30)}, "break_start"),
])
def test_validation_errors(kwargs, field):
    with pytest.raises(ValidationError) as e:
        gen(**kwargs)
    assert field in fields_of(e)


def test_90_day_range_allowed():
    gen(end_date=MON + timedelta(days=89), interval=60, weekdays=[0])
