"""Phase 3: booking rules (3.1), cancel rules (3.2), patient availability + doctor filters (3.4).

The clock is frozen at 2030-06-15 12:00 in the clinic timezone (Asia/Kolkata).
"""
from datetime import date, datetime, time, timedelta, timezone

import pytest

import utils.timeutils as timeutils
from extensions import db
from models.appointment import Appointment
from models.availability import AvailabilitySlot
from repositories.availability_repository import AvailabilityRepository
from repositories.doctor_repository import DoctorRepository

TODAY = date(2030, 6, 15)
NOW_UTC = datetime(2030, 6, 15, 6, 30, tzinfo=timezone.utc)  # 12:00 IST


@pytest.fixture(autouse=True)
def frozen_clock(monkeypatch):
    monkeypatch.setattr(timeutils, "utcnow", lambda: NOW_UTC)


@pytest.fixture
def slot(app):
    def _make(doctor, day=TODAY + timedelta(days=1), start=time(10, 0), minutes=30, status="available"):
        end = (datetime.combine(day, start) + timedelta(minutes=minutes)).time()
        s = AvailabilityRepository.create(doctor_id=doctor.id, slot_date=day, start_time=start, end_time=end)
        if status != "available":
            AvailabilityRepository.set_status(s, status)
            db.session.commit()
        return s
    return _make


@pytest.fixture
def patient(make_patient, auth_header):
    """(user, headers)"""
    def _make(**kw):
        user = make_patient(**kw)
        return user, auth_header(user)
    return _make


def book(client, headers, slot_id):
    return client.post("/appointments", json={"slot_id": slot_id}, headers=headers)


def test_clock_is_frozen(app):
    assert timeutils.clinic_today() == TODAY


# ======================= 3.1 booking =======================

@pytest.mark.parametrize("payload", [{}, {"slot_id": None}, {"slot_id": ""},
                                     {"slot_id": "abc"}, {"slot_id": True}, {"slot_id": 1.5},
                                     {"slot_id": 0}, {"slot_id": -3}])
def test_book_rejects_bad_slot_id(client, patient, payload):
    _, h = patient()
    res = client.post("/appointments", json=payload, headers=h)
    assert res.status_code == 400
    assert "slot_id" in res.get_json().get("fields", {})


def test_book_without_json_body_400(client, patient):
    _, h = patient()
    assert client.post("/appointments", data="x", content_type="text/plain", headers=h).status_code == 400


def test_book_unknown_slot_404(client, patient):
    _, h = patient()
    assert book(client, h, 9999).status_code == 404


def test_book_string_digit_slot_id_accepted(client, patient, make_doctor, slot):
    _, doctor = make_doctor()
    s = slot(doctor)
    _, h = patient()
    assert book(client, h, str(s.id)).status_code == 201


@pytest.mark.parametrize("day,start,expected", [
    (TODAY - timedelta(days=1), time(15, 0), 400),   # yesterday
    (TODAY, time(11, 0), 400),                        # earlier today
    (TODAY, time(12, 0), 400),                        # exactly now: must be strictly future
    (TODAY, time(12, 30), 201),                       # later today
    (TODAY + timedelta(days=1), time(9, 0), 201),     # tomorrow
])
def test_book_requires_future_slot(client, patient, make_doctor, slot, day, start, expected):
    _, doctor = make_doctor()
    s = slot(doctor, day=day, start=start)
    _, h = patient()
    res = book(client, h, s.id)
    assert res.status_code == expected
    if expected == 400:
        assert res.get_json() == {"error": "Slot is in the past"}


def test_book_blocked_slot_409(client, patient, make_doctor, slot):
    _, doctor = make_doctor()
    s = slot(doctor, status="blocked")
    _, h = patient()
    res = book(client, h, s.id)
    assert res.status_code == 409
    assert res.get_json() == {"error": "Slot is not available"}


def test_book_booked_slot_409(client, patient, make_doctor, slot):
    _, doctor = make_doctor()
    s = slot(doctor)
    assert book(client, patient()[1], s.id).status_code == 201
    res = book(client, patient()[1], s.id)
    assert res.status_code == 409
    assert res.get_json() == {"error": "Slot already booked"}


def test_book_inactive_doctor_404(client, patient, make_doctor, slot):
    _, doctor = make_doctor()
    s = slot(doctor)
    DoctorRepository.set_active(doctor, False)
    db.session.commit()
    assert book(client, patient()[1], s.id).status_code == 404


def test_patient_cannot_double_book_overlapping_time(client, patient, make_doctor, slot):
    _, doc_a = make_doctor()
    _, doc_b = make_doctor()
    a = slot(doc_a, start=time(10, 0))
    same = slot(doc_b, start=time(10, 0))
    overlap = slot(doc_b, start=time(10, 15), minutes=30)
    adjacent = slot(doc_b, start=time(10, 30))
    _, h = patient()

    assert book(client, h, a.id).status_code == 201
    for s in (same, overlap):
        res = book(client, h, s.id)
        assert res.status_code == 409
        assert res.get_json() == {"error": "You already have an appointment at this time"}
    assert book(client, h, adjacent.id).status_code == 201
    # another patient can still take the same time with a different doctor
    assert book(client, patient()[1], same.id).status_code == 201


def test_double_booking_check_ignores_cancelled(client, patient, make_doctor, slot):
    _, doc_a = make_doctor()
    _, doc_b = make_doctor()
    a, b = slot(doc_a), slot(doc_b)
    _, h = patient()
    appt_id = book(client, h, a.id).get_json()["appointment_id"]
    client.post(f"/appointments/{appt_id}/cancel", headers=h)
    assert book(client, h, b.id).status_code == 201


def test_whatsapp_failure_does_not_block_booking(client, patient, make_doctor, slot, monkeypatch):
    import services.whatsapp_service as wa

    def boom(*a, **kw):
        raise RuntimeError("twilio down")
    monkeypatch.setattr(wa, "_post", boom)

    _, doctor = make_doctor()
    s = slot(doctor)
    res = book(client, patient()[1], s.id)
    assert res.status_code == 201
    assert res.get_json()["whatsapp_status"] == "error"
    appt = Appointment.query.filter_by(slot_id=s.id, status="scheduled").one()
    assert appt.whatsapp_status == "error"


def test_unexpected_error_is_generic_500_and_rolled_back(client, patient, make_doctor, slot, monkeypatch):
    from repositories.appointment_repository import AppointmentRepository

    def boom(**kw):
        raise RuntimeError("secret internal detail")
    monkeypatch.setattr(AppointmentRepository, "create", staticmethod(boom))

    _, doctor = make_doctor()
    s = slot(doctor)
    res = book(client, patient()[1], s.id)
    assert res.status_code == 500
    assert "secret" not in res.get_data(as_text=True)
    db.session.expire_all()
    assert db.session.get(AvailabilitySlot, s.id).status == "available"


# ======================= 3.2 cancel =======================

def test_cancel_future_reopens_slot(client, patient, make_doctor, slot, sent_whatsapp):
    doc_user, doctor = make_doctor(email="doc@example.com")
    s = slot(doctor)
    _, h = patient(email="pat@example.com", phone="+919800000001")
    appt_id = book(client, h, s.id).get_json()["appointment_id"]
    sent_whatsapp.clear()

    assert client.post(f"/appointments/{appt_id}/cancel", headers=h).status_code == 200
    db.session.expire_all()
    appt = db.session.get(Appointment, appt_id)
    assert (appt.status, appt.cancelled_by) == ("cancelled", "patient")
    assert appt.cancelled_at is not None
    slot_row = db.session.get(AvailabilitySlot, s.id)
    assert (slot_row.status, slot_row.is_booked) == ("available", False)
    # Patient only — doctors are never messaged.
    assert [m["To"] for m in sent_whatsapp] == ["whatsapp:+919800000001"]
    assert "cancelled" in sent_whatsapp[0]["Body"]
    assert appt.whatsapp_kind == "cancellation"


def _seed_appointment(doctor, user, s):
    AvailabilityRepository.mark_as_booked(s)
    appt = Appointment(doctor_id=doctor.id, patient_id=user.id, slot_id=s.id, status="scheduled",
                       booked_by="patient")
    db.session.add(appt)
    db.session.commit()
    return appt


def test_past_appointment_cannot_be_cancelled(client, patient, make_doctor, slot, manager_header):
    """Ended appointments are completed history: neither patient nor manager can cancel."""
    _, doctor = make_doctor()
    s = slot(doctor, day=TODAY - timedelta(days=2))
    user, h = patient()
    appt = _seed_appointment(doctor, user, s)

    for url, headers in ((f"/appointments/{appt.id}/cancel", h),
                         (f"/manager/appointments/{appt.id}/cancel", manager_header)):
        res = client.post(url, headers=headers)
        assert res.status_code == 409
        assert res.get_json() == {"error": "Appointment already completed"}
    db.session.expire_all()
    assert db.session.get(AvailabilitySlot, s.id).status == "booked"
    assert db.session.get(Appointment, appt.id).status == "scheduled"


def test_in_progress_appointment_patient_cannot_cancel_manager_can(client, patient, make_doctor, slot,
                                                                     manager_header):
    """Started but not ended (11:45-12:15 at 12:00): too late for the patient; the manager can
    still cancel, and the slot is NOT reopened because it can no longer be booked."""
    _, doctor = make_doctor()
    s = slot(doctor, day=TODAY, start=time(11, 45))
    user, h = patient()
    appt = _seed_appointment(doctor, user, s)

    res = client.post(f"/appointments/{appt.id}/cancel", headers=h)
    assert res.status_code == 400
    res = client.post(f"/manager/appointments/{appt.id}/cancel", headers=manager_header)
    assert res.status_code == 200 and res.get_json()["slot_reopened"] is False
    db.session.expire_all()
    a = db.session.get(Appointment, appt.id)
    assert (a.status, a.cancelled_by) == ("cancelled", "manager")
    assert db.session.get(AvailabilitySlot, s.id).status == "booked"


def test_cancel_twice_409(client, patient, make_doctor, slot):
    _, doctor = make_doctor()
    s = slot(doctor)
    _, h = patient()
    appt_id = book(client, h, s.id).get_json()["appointment_id"]
    assert client.post(f"/appointments/{appt_id}/cancel", headers=h).status_code == 200
    assert client.post(f"/appointments/{appt_id}/cancel", headers=h).status_code == 409


def test_cancel_ownership(client, patient, make_doctor, slot, auth_header):
    doc_user, doctor = make_doctor()
    s = slot(doctor)
    _, owner = patient()
    appt_id = book(client, owner, s.id).get_json()["appointment_id"]

    assert client.post(f"/appointments/{appt_id}/cancel", headers=patient()[1]).status_code == 403
    # Even the appointment's own doctor can't cancel: that is the manager's job.
    for url in (f"/appointments/{appt_id}/cancel", f"/manager/appointments/{appt_id}/cancel"):
        assert client.post(url, headers=auth_header(doc_user)).status_code == 403
    assert db.session.get(Appointment, appt_id).status == "scheduled"


def test_cancel_whatsapp_failure_does_not_block(client, patient, make_doctor, slot, monkeypatch):
    import services.whatsapp_service as wa

    def boom(*a, **kw):
        raise RuntimeError("twilio down")
    monkeypatch.setattr(wa, "_post", boom)

    _, doctor = make_doctor()
    s = slot(doctor)
    _, h = patient()
    appt_id = book(client, h, s.id).get_json()["appointment_id"]
    assert client.post(f"/appointments/{appt_id}/cancel", headers=h).status_code == 200


# ======================= 3.4 availability =======================

def _availability(client, h, doctor_id, **params):
    return client.get(f"/patient/doctors/{doctor_id}/availability", query_string=params, headers=h)


def test_availability_only_future_available(client, patient, make_doctor, slot):
    _, doctor = make_doctor()
    slot(doctor, day=TODAY - timedelta(days=1), start=time(15))     # past day
    slot(doctor, day=TODAY, start=time(11))                          # earlier today
    slot(doctor, day=TODAY, start=time(12))                          # exactly now
    later = slot(doctor, day=TODAY, start=time(12, 30))              # later today
    slot(doctor, day=TODAY + timedelta(days=1), start=time(9), status="blocked")
    slot(doctor, day=TODAY + timedelta(days=1), start=time(10), status="booked")
    tomorrow = slot(doctor, day=TODAY + timedelta(days=1), start=time(11))

    res = _availability(client, patient()[1], doctor.id)
    assert res.status_code == 200
    body = res.get_json()
    assert [s["slot_id"] for s in body["data"]] == [later.id, tomorrow.id]
    assert body["data"][0] == {"slot_id": later.id, "date": "2030-06-15",
                               "start_time": "12:30", "end_time": "13:00"}


def test_availability_default_window_14_days(client, patient, make_doctor, slot):
    _, doctor = make_doctor()
    inside = slot(doctor, day=TODAY + timedelta(days=13))
    slot(doctor, day=TODAY + timedelta(days=14))
    body = _availability(client, patient()[1], doctor.id).get_json()
    assert [s["slot_id"] for s in body["data"]] == [inside.id]
    assert (body["from"], body["to"]) == ("2030-06-15", "2030-06-28")


def test_availability_custom_range_and_ordering(client, patient, make_doctor, slot):
    _, doctor = make_doctor()
    d20, d21 = TODAY + timedelta(days=20), TODAY + timedelta(days=21)
    b = slot(doctor, day=d21, start=time(9))
    a2 = slot(doctor, day=d20, start=time(14))
    a1 = slot(doctor, day=d20, start=time(9))
    slot(doctor, day=TODAY + timedelta(days=22))

    body = _availability(client, patient()[1], doctor.id,
                         **{"from": d20.isoformat(), "to": d21.isoformat()}).get_json()
    assert [s["slot_id"] for s in body["data"]] == [a1.id, a2.id, b.id]


def test_availability_past_from_is_clamped_to_today(client, patient, make_doctor, slot):
    _, doctor = make_doctor()
    slot(doctor, day=TODAY - timedelta(days=3))
    body = _availability(client, patient()[1], doctor.id,
                         **{"from": (TODAY - timedelta(days=5)).isoformat()}).get_json()
    assert body["data"] == []
    assert body["from"] == TODAY.isoformat()


@pytest.mark.parametrize("params", [
    {"from": "2030-13-01"},
    {"to": "tomorrow"},
    {"from": "2030-06-20", "to": "2030-06-19"},
    {"from": "2030-06-15", "to": "2030-09-13"},   # 91 days
])
def test_availability_bad_range_400(client, patient, make_doctor, params):
    _, doctor = make_doctor()
    assert _availability(client, patient()[1], doctor.id, **params).status_code == 400


# ======================= 3.4 doctor filters =======================

def _doctors(client, h, **params):
    return client.get("/patient/doctors", query_string=params, headers=h).get_json()


def test_doctor_filters(client, patient, make_doctor):
    _, cardio = make_doctor(name="Asha Rao", specialization="Cardiology")
    _, cardio2 = make_doctor(name="Vikram Nair", specialization="cardiology")
    _, neuro = make_doctor(name="Rahul Cardin", specialization="Neurology")
    _, h = patient()

    ids = lambda body: [d["id"] for d in body["data"]]
    assert ids(_doctors(client, h, specialization="CARDIOLOGY")) == [cardio.id, cardio2.id]
    assert ids(_doctors(client, h, q="asha")) == [cardio.id]
    assert ids(_doctors(client, h, q="card")) == [cardio.id, cardio2.id, neuro.id]  # name or specialty
    assert ids(_doctors(client, h, q="card", specialization="neurology")) == [neuro.id]
    assert ids(_doctors(client, h, q="%")) == []      # wildcards are literal
    assert ids(_doctors(client, h, q="   ")) == [cardio.id, cardio2.id, neuro.id]


def test_get_single_doctor(client, patient, make_doctor):
    _, doc = make_doctor(name="Asha Rao", specialization="Cardiology")
    _, h = patient()
    res = client.get(f"/patient/doctors/{doc.id}", headers=h)
    assert res.status_code == 200
    assert res.get_json()["data"] == {
        "id": doc.id, "name": "Asha Rao", "designation": doc.designation, "specialization": "Cardiology",
        "qualifications": None, "about": None,
    }
    assert client.get("/patient/doctors/9999", headers=h).status_code == 404


def test_get_single_doctor_hides_inactive(client, patient, make_doctor):
    _, doc = make_doctor()
    doc.is_active = False
    db.session.commit()
    _, h = patient()
    assert client.get(f"/patient/doctors/{doc.id}", headers=h).status_code == 404


def test_my_appointments_include_doctor_id_and_specialization(client, patient, make_doctor, slot):
    _, doc = make_doctor(specialization="Neurology")
    _, h = patient()
    s = slot(doc)
    assert book(client, h, s.id).status_code == 201
    [appt] = client.get("/appointments/my", headers=h).get_json()["data"]
    assert appt["doctor_id"] == doc.id
    assert appt["specialization"] == "Neurology"


def test_doctor_list_pagination_bounds(client, patient, make_doctor):
    for _ in range(3):
        make_doctor()
    _, h = patient()
    body = _doctors(client, h, page=0, limit=1000)
    assert body["page"] == 1
    assert len(body["data"]) == 3
    assert _doctors(client, h, limit=2)["total_pages"] == 2
