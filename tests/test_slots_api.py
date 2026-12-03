"""Manager slot management: bulk generate, weekly matrix, toggle, block-day, delete.

Clock frozen at Saturday 2030-06-15 12:00 clinic time.
"""
from datetime import date, datetime, time, timedelta, timezone

import pytest

import utils.timeutils as timeutils
from extensions import db
from models.availability import AvailabilitySlot
from repositories.availability_repository import AvailabilityRepository
from repositories.doctor_repository import DoctorRepository

TODAY = date(2030, 6, 15)                 # Saturday
MON = date(2030, 6, 17)
NOW_UTC = datetime(2030, 6, 15, 6, 30, tzinfo=timezone.utc)   # 12:00 IST


@pytest.fixture(autouse=True)
def frozen_clock(monkeypatch):
    monkeypatch.setattr(timeutils, "utcnow", lambda: NOW_UTC)


@pytest.fixture
def doctor(make_doctor, manager_header):
    """(doctor_model, manager headers) — the manager acts on this doctor's slots."""
    _, doc = make_doctor()
    return doc, manager_header


def bulk_url(doc):
    return f"/manager/doctors/{doc.id}/slots/bulk"


def week_url(doc):
    return f"/manager/doctors/{doc.id}/slots"


def block_url(doc):
    return f"/manager/doctors/{doc.id}/slots/block-day"


@pytest.fixture
def slot(app):
    def _make(doc, day=MON, start=time(10), end=None, status="available"):
        end = end or (datetime.combine(day, start) + timedelta(minutes=30)).time()
        s = AvailabilityRepository.create(doctor_id=doc.id, slot_date=day, start_time=start, end_time=end)
        if status != "available":
            AvailabilityRepository.set_status(s, status)
            db.session.commit()
        return s
    return _make


@pytest.fixture
def book(client, make_patient, auth_header):
    def _book(slot_id):
        h = auth_header(make_patient(name="Riya Patient"))
        res = client.post("/appointments", json={"slot_id": slot_id}, headers=h)
        assert res.status_code == 201
        return res.get_json()["appointment_id"], h
    return _book


BULK = {
    "start_date": "2030-06-17", "end_date": "2030-06-21",
    "weekdays": [0, 1, 2, 3, 4],
    "start_time": "09:00", "end_time": "17:00", "interval_minutes": 30,
    "break_start": "13:00", "break_end": "14:00",
}


def slots_of(doc):
    return AvailabilitySlot.query.filter_by(doctor_id=doc.id).order_by(
        AvailabilitySlot.date, AvailabilitySlot.start_time).all()


# ======================= 4.2 bulk =======================

def test_bulk_creates_week(client, doctor):
    doc, h = doctor
    res = client.post(bulk_url(doc), json=BULK, headers=h)
    assert res.status_code == 201
    assert res.get_json() == {"message": "Created 70 slots", "created": 70, "skipped": 0,
                              "data": {"from": "2030-06-17", "to": "2030-06-21"}}
    rows = slots_of(doc)
    assert len(rows) == 70
    assert all(r.status == "available" and r.is_booked is False for r in rows)


def test_bulk_defaults_to_mon_fri(client, doctor):
    doc, h = doctor
    body = {k: v for k, v in BULK.items() if k != "weekdays"}
    body.update(start_date="2030-06-17", end_date="2030-06-23")   # Mon..Sun
    assert client.post(bulk_url(doc), json=body, headers=h).get_json()["created"] == 70


def test_bulk_without_break(client, doctor):
    doc, h = doctor
    body = {k: v for k, v in BULK.items() if not k.startswith("break")}
    body["break_start"] = ""          # blank counts as no break
    assert client.post(bulk_url(doc), json=body, headers=h).get_json()["created"] == 80


def test_bulk_skips_overlapping_existing(client, doctor, slot):
    doc, h = doctor
    slot(doc, day=MON, start=time(9), end=time(9, 30))
    slot(doc, day=MON, start=time(10, 15), end=time(10, 45))     # overlaps 10:00 and 10:30
    res = client.post(bulk_url(doc), json=BULK, headers=h).get_json()
    assert (res["created"], res["skipped"]) == (67, 3)


def test_bulk_is_idempotent(client, doctor):
    doc, h = doctor
    client.post(bulk_url(doc), json=BULK, headers=h)
    res = client.post(bulk_url(doc), json=BULK, headers=h).get_json()
    assert (res["created"], res["skipped"]) == (0, 70)
    assert len(slots_of(doc)) == 70


def test_bulk_other_doctors_slots_do_not_block(client, doctor, make_doctor, slot):
    doc, h = doctor
    _, other = make_doctor()
    slot(other, day=MON, start=time(9))
    assert client.post(bulk_url(doc), json=BULK, headers=h).get_json()["created"] == 70


def test_bulk_ignores_client_sent_slot_list(client, doctor):
    doc, h = doctor
    body = {**BULK, "slots": [{"date": "2030-06-17", "start_time": "03:00", "end_time": "03:30"}]}
    client.post(bulk_url(doc), json=body, headers=h)
    assert not any(r.start_time == time(3) for r in slots_of(doc))


@pytest.mark.parametrize("change,field", [
    ({"start_date": None}, "start_date"),
    ({"start_date": "17-06-2030"}, "start_date"),
    ({"start_time": "9am"}, "start_time"),
    ({"interval_minutes": "abc"}, "interval_minutes"),
    ({"interval_minutes": 25}, "interval_minutes"),
    ({"weekdays": "0,1"}, "weekdays"),
    ({"weekdays": []}, "weekdays"),
    ({"start_date": "2030-06-14"}, "start_date"),                       # past
    ({"end_date": "2030-09-30"}, "end_date"),                           # > 90 days
    ({"break_end": None}, "break_end"),
    ({"break_start": "08:00"}, "break_start"),
    ({"weekdays": [5, 6]}, "weekdays"),                                 # no slots in range
])
def test_bulk_validation(client, doctor, change, field):
    doc, h = doctor
    res = client.post(bulk_url(doc), json={**BULK, **change}, headers=h)
    assert res.status_code == 400
    assert field in res.get_json()["fields"]
    assert slots_of(doc) == []


def test_bulk_cap_1000(client, doctor):
    doc, h = doctor
    body = {**BULK, "end_date": "2030-08-31", "weekdays": list(range(7)), "interval_minutes": 15,
            "break_start": None, "break_end": None}
    res = client.post(bulk_url(doc), json=body, headers=h)
    assert res.status_code == 400
    assert "1000" in res.get_json()["fields"]["end_date"]


def test_bulk_today_only_future_times(client, doctor):
    doc, h = doctor
    body = {**BULK, "start_date": "2030-06-15", "end_date": "2030-06-15", "weekdays": [5],
            "interval_minutes": 60, "break_start": None, "break_end": None}
    assert client.post(bulk_url(doc), json=body, headers=h).get_json()["created"] == 4


def test_bulk_for_inactive_doctor_allowed_but_hidden_from_patients(client, doctor, make_patient, auth_header):
    """Managers may prepare an inactive doctor's schedule; patients still can't see or book it."""
    doc, h = doctor
    DoctorRepository.set_active(doc, False)
    db.session.commit()
    assert client.post(bulk_url(doc), json=BULK, headers=h).get_json()["created"] == 70
    res = client.get(f"/patient/doctors/{doc.id}/availability", headers=auth_header(make_patient()))
    assert res.status_code == 404


def test_bulk_unknown_doctor_404(client, manager_header):
    res = client.post("/manager/doctors/9999/slots/bulk", json=BULK, headers=manager_header)
    assert res.status_code == 404
    assert client.get("/manager/doctors/9999/slots", headers=manager_header).status_code == 404
    assert client.post("/manager/doctors/9999/slots/block-day", json={"date": "2030-06-17"},
                       headers=manager_header).status_code == 404


def test_bulk_slots_visible_to_patients(client, doctor, make_patient, auth_header):
    doc, h = doctor
    client.post(bulk_url(doc), json=BULK, headers=h)
    res = client.get(f"/patient/doctors/{doc.id}/availability", headers=auth_header(make_patient()))
    assert len(res.get_json()["data"]) == 70


# ======================= 4.3 matrix =======================

def test_week_matrix(client, doctor, make_doctor, slot, book):
    doc, h = doctor
    _, other = make_doctor()
    sun_before = slot(doc, day=MON - timedelta(days=1))
    booked = slot(doc, day=MON, start=time(9))
    blocked = slot(doc, day=MON, start=time(10), status="blocked")
    free = slot(doc, day=MON + timedelta(days=6), start=time(11))
    slot(doc, day=MON + timedelta(days=7))                        # next week
    slot(other, day=MON, start=time(12))                          # other doctor
    book(booked.id)

    res = client.get(week_url(doc), query_string={"week_start": "2030-06-17"}, headers=h)
    body = res.get_json()
    assert res.status_code == 200
    assert (body["week_start"], body["week_end"]) == ("2030-06-17", "2030-06-23")
    assert body["data"] == [
        {"slot_id": booked.id, "date": "2030-06-17", "start_time": "09:00", "end_time": "09:30",
         "status": "booked", "patient_name": "Riya Patient"},
        {"slot_id": blocked.id, "date": "2030-06-17", "start_time": "10:00", "end_time": "10:30",
         "status": "blocked"},
        {"slot_id": free.id, "date": "2030-06-23", "start_time": "11:00", "end_time": "11:30",
         "status": "available"},
    ]
    assert sun_before.id not in [s["slot_id"] for s in body["data"]]


def test_week_matrix_cancelled_history_has_no_patient(client, doctor, slot, book):
    doc, h = doctor
    s = slot(doc)
    appt_id, ph = book(s.id)
    client.post(f"/appointments/{appt_id}/cancel", headers=ph)
    data = client.get(week_url(doc), query_string={"week_start": "2030-06-17"}, headers=h).get_json()["data"]
    assert data == [{"slot_id": s.id, "date": "2030-06-17", "start_time": "10:00",
                     "end_time": "10:30", "status": "available"}]


def test_week_defaults_to_current_monday(client, doctor):
    doc, h = doctor
    body = client.get(week_url(doc), headers=h).get_json()
    assert body["week_start"] == "2030-06-10"     # Monday of the week containing Sat 15th


def test_week_bad_date_400(client, doctor):
    doc, h = doctor
    assert client.get(week_url(doc), query_string={"week_start": "nope"}, headers=h).status_code == 400


# ======================= 4.3 toggle =======================

def _patch(client, h, slot_id, status):
    return client.patch(f"/manager/slots/{slot_id}", json={"status": status}, headers=h)


def test_toggle_available_blocked(client, doctor, slot, make_patient, auth_header):
    doc, h = doctor
    s = slot(doc)
    ph = auth_header(make_patient())
    avail = lambda: [x["slot_id"] for x in
                     client.get(f"/patient/doctors/{doc.id}/availability", headers=ph).get_json()["data"]]

    res = _patch(client, h, s.id, "blocked")
    assert res.status_code == 200
    assert res.get_json()["data"]["status"] == "blocked"
    assert avail() == []
    assert _patch(client, h, s.id, "blocked").status_code == 200      # idempotent
    assert _patch(client, h, s.id, "available").get_json()["data"]["status"] == "available"
    assert avail() == [s.id]


def test_toggle_booked_409(client, doctor, slot, book):
    doc, h = doctor
    s = slot(doc)
    book(s.id)
    assert _patch(client, h, s.id, "blocked").status_code == 409


def test_toggle_rules(client, doctor, make_doctor, slot):
    doc, h = doctor
    _, other = make_doctor()
    theirs = slot(other)
    past = slot(doc, day=TODAY, start=time(11))
    mine = slot(doc)

    assert _patch(client, h, theirs.id, "blocked").status_code == 200   # any doctor's slot
    assert _patch(client, h, 9999, "blocked").status_code == 404
    assert _patch(client, h, past.id, "blocked").status_code == 400
    assert _patch(client, h, mine.id, "booked").status_code == 400
    assert client.patch(f"/manager/slots/{mine.id}", json={}, headers=h).status_code == 400
    db.session.expire_all()
    assert db.session.get(AvailabilitySlot, theirs.id).status == "blocked"
    assert db.session.get(AvailabilitySlot, mine.id).status == "available"


# ======================= 4.3 block day =======================

def test_block_day(client, doctor, slot, book):
    doc, h = doctor
    a = slot(doc, start=time(9))
    b = slot(doc, start=time(10))
    c = slot(doc, start=time(11), status="blocked")
    d = slot(doc, start=time(12))
    other_day = slot(doc, day=MON + timedelta(days=1))
    book(d.id)

    res = client.post(block_url(doc), json={"date": "2030-06-17"}, headers=h)
    assert res.status_code == 200
    assert res.get_json() == {"blocked": 2, "skipped_booked": 1, "date": "2030-06-17"}
    db.session.expire_all()
    status = lambda s: db.session.get(AvailabilitySlot, s.id).status
    assert [status(x) for x in (a, b, c, d, other_day)] == ["blocked", "blocked", "blocked", "booked", "available"]


def test_block_today_only_future_slots(client, doctor, slot):
    doc, h = doctor
    earlier = slot(doc, day=TODAY, start=time(11))
    later = slot(doc, day=TODAY, start=time(15))
    res = client.post(block_url(doc), json={"date": TODAY.isoformat()}, headers=h)
    assert res.get_json()["blocked"] == 1
    db.session.expire_all()
    assert db.session.get(AvailabilitySlot, earlier.id).status == "available"
    assert db.session.get(AvailabilitySlot, later.id).status == "blocked"


def test_block_day_validation(client, doctor):
    doc, h = doctor
    assert client.post(block_url(doc), json={"date": "2030-06-14"}, headers=h).status_code == 400
    assert client.post(block_url(doc), json={}, headers=h).status_code == 400


# ======================= 4.3 delete =======================

def test_delete_slot(client, doctor, slot, book):
    doc, h = doctor
    fresh, used = slot(doc, start=time(9)), slot(doc, start=time(10))
    appt_id, ph = book(used.id)
    client.post(f"/appointments/{appt_id}/cancel", headers=ph)       # history only

    assert client.delete(f"/manager/slots/{used.id}", headers=h).status_code == 409
    assert client.delete(f"/manager/slots/{fresh.id}", headers=h).status_code == 200
    assert client.delete(f"/manager/slots/{fresh.id}", headers=h).status_code == 404
    db.session.expire_all()
    assert db.session.get(AvailabilitySlot, fresh.id) is None
    assert db.session.get(AvailabilitySlot, used.id) is not None
