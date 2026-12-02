"""Phase 2 behaviour: slot status (2.1), appointment history (2.2), doctor soft-deactivate (2.3)."""
from datetime import time, timedelta

import pytest

from extensions import db
from models.appointment import Appointment
from models.availability import AvailabilitySlot
from models.doctor import Doctor
from models.user import User
from repositories.availability_repository import AvailabilityRepository
from tests.conftest import TEST_PASSWORD
from utils.timeutils import clinic_today


@pytest.fixture
def make_slot(app):
    def _make(doctor, days_ahead=7, start=time(9, 0), end=time(9, 30)):
        return AvailabilityRepository.create(
            doctor_id=doctor.id,
            slot_date=clinic_today() + timedelta(days=days_ahead),
            start_time=start,
            end_time=end,
        )
    return _make


def _book(client, headers, slot_id):
    return client.post("/appointments", json={"slot_id": slot_id}, headers=headers)


# ---------------- 2.1 slot status ----------------

def test_legacy_create_slot_sets_status_and_flag(client, make_doctor, auth_header):
    user, doctor = make_doctor()
    day = (clinic_today() + timedelta(days=3)).isoformat()
    res = client.post("/doctor/availability", headers=auth_header(user),
                      json={"date": day, "start_time": "10:00", "end_time": "10:30"})
    assert res.status_code == 201
    slot = db.session.get(AvailabilitySlot, res.get_json()["slot_id"])
    assert (slot.status, slot.is_booked) == ("available", False)
    assert slot.created_at is not None


def test_legacy_create_duplicate_slot_409(client, make_doctor, auth_header):
    user, _ = make_doctor()
    body = {"date": (clinic_today() + timedelta(days=3)).isoformat(),
            "start_time": "10:00", "end_time": "10:30"}
    assert client.post("/doctor/availability", headers=auth_header(user), json=body).status_code == 201
    res = client.post("/doctor/availability", headers=auth_header(user), json=body)
    assert res.status_code == 409


def test_booking_writes_status_and_flag(client, make_patient, make_doctor, make_slot, auth_header):
    _, doctor = make_doctor()
    slot = make_slot(doctor)
    assert _book(client, auth_header(make_patient()), slot.id).status_code == 201
    db.session.refresh(slot)
    assert (slot.status, slot.is_booked) == ("booked", True)


def test_blocked_slot_hidden_and_not_bookable(client, make_patient, make_doctor, make_slot, auth_header):
    _, doctor = make_doctor()
    free, blocked = make_slot(doctor, start=time(9, 0)), make_slot(doctor, start=time(10), end=time(10, 30))
    AvailabilityRepository.mark_as_blocked(blocked)
    db.session.commit()

    headers = auth_header(make_patient())
    ids = [s["slot_id"] for s in
           client.get(f"/patient/doctors/{doctor.id}/availability", headers=headers).get_json()["data"]]
    assert ids == [free.id]
    assert _book(client, headers, blocked.id).status_code == 409


# ---------------- 2.2 appointment history ----------------

def test_book_cancel_rebook_keeps_history(client, make_patient, make_doctor, make_slot, auth_header):
    _, doctor = make_doctor()
    slot = make_slot(doctor)
    p1, p2 = auth_header(make_patient()), auth_header(make_patient())

    first = _book(client, p1, slot.id).get_json()["appointment_id"]
    assert client.post(f"/appointments/{first}/cancel", headers=p1).status_code == 200
    assert _book(client, p2, slot.id).status_code == 201

    rows = Appointment.query.filter_by(slot_id=slot.id).order_by(Appointment.id).all()
    assert [r.status for r in rows] == ["cancelled", "booked"]
    assert rows[0].cancelled_by == "patient"
    assert rows[0].cancelled_at is not None
    db.session.refresh(slot)
    assert slot.status == "booked"


def test_doctor_cancel_records_who(client, make_patient, make_doctor, make_slot, auth_header):
    doc_user, doctor = make_doctor()
    slot = make_slot(doctor)
    appt_id = _book(client, auth_header(make_patient()), slot.id).get_json()["appointment_id"]
    assert client.post(f"/appointments/{appt_id}/cancel", headers=auth_header(doc_user)).status_code == 200
    assert db.session.get(Appointment, appt_id).cancelled_by == "doctor"


def test_second_booking_on_same_slot_409(client, make_patient, make_doctor, make_slot, auth_header):
    _, doctor = make_doctor()
    slot = make_slot(doctor)
    assert _book(client, auth_header(make_patient()), slot.id).status_code == 201
    assert _book(client, auth_header(make_patient()), slot.id).status_code == 409
    assert Appointment.query.filter_by(slot_id=slot.id).count() == 1


def test_db_index_rejects_second_active_booking_even_if_slot_says_available(
        client, make_patient, make_doctor, make_slot, auth_header):
    """Simulates the race: the slot row looks free, but an active booking already exists."""
    _, doctor = make_doctor()
    slot = make_slot(doctor)
    _book(client, auth_header(make_patient()), slot.id)
    AvailabilityRepository.mark_as_available(slot)  # corrupt the status on purpose
    db.session.commit()

    assert _book(client, auth_header(make_patient()), slot.id).status_code == 409
    assert Appointment.query.filter_by(slot_id=slot.id, status="booked").count() == 1


# ---------------- 2.3 doctor soft-deactivate ----------------

def test_delete_account_soft_deactivates(client, app, make_patient, make_doctor, make_slot,
                                         auth_header, sent_whatsapp):
    doc_user, doctor = make_doctor(email="leaving@example.com")
    patient = make_patient(email="pat@example.com", phone="+919800000002")
    p_headers = auth_header(patient)

    past = make_slot(doctor, days_ahead=-3)
    past_appt = Appointment(doctor_id=doctor.id, patient_id=patient.id, slot_id=past.id, status="booked")
    AvailabilityRepository.mark_as_booked(past)
    db.session.add(past_appt)
    db.session.commit()

    future_free = make_slot(doctor, start=time(9))
    future_booked = make_slot(doctor, start=time(10), end=time(10, 30))
    appt_id = _book(client, p_headers, future_booked.id).get_json()["appointment_id"]
    sent_whatsapp.clear()

    res = client.delete("/doctor/account", headers=auth_header(doc_user))
    assert res.status_code == 200
    assert res.get_json()["cancelled_appointments"] == 1

    db.session.expire_all()
    assert db.session.get(Doctor, doctor.id).is_active is False
    assert db.session.get(User, doc_user.id) is not None            # user row kept
    assert db.session.get(AvailabilitySlot, future_free.id).status == "blocked"
    assert db.session.get(AvailabilitySlot, future_booked.id).status == "blocked"
    assert db.session.get(AvailabilitySlot, past.id).status == "booked"   # history untouched
    cancelled = db.session.get(Appointment, appt_id)
    assert (cancelled.status, cancelled.cancelled_by) == ("cancelled", "doctor")
    assert db.session.get(Appointment, past_appt.id).status == "booked"
    assert [m["To"] for m in sent_whatsapp] == ["whatsapp:+919800000002"]  # patient only
    assert cancelled.whatsapp_kind == "cancellation"

    # patient still sees their history with the doctor's name
    mine = client.get("/appointments/my", headers=p_headers).get_json()["data"]
    assert {a["appointment_id"] for a in mine} == {appt_id, past_appt.id}


def test_deactivated_doctor_hidden_and_locked_out(client, make_patient, make_doctor, make_slot, auth_header):
    doc_user, doctor = make_doctor(email="gone@example.com")
    _, other = make_doctor()
    make_slot(doctor)
    client.delete("/doctor/account", headers=auth_header(doc_user))
    p_headers = auth_header(make_patient())

    listed = [d["id"] for d in client.get("/patient/doctors", headers=p_headers).get_json()["data"]]
    assert listed == [other.id]
    assert client.get(f"/patient/doctors/{doctor.id}/availability", headers=p_headers).status_code == 404

    res = client.post("/auth/login", json={"email": "gone@example.com", "password": TEST_PASSWORD})
    assert res.status_code == 403
    assert res.get_json() == {"error": "This account has been deactivated"}
    # wrong password still looks like any other bad login
    assert client.post("/auth/login", json={"email": "gone@example.com", "password": "x"}).status_code == 401

    day = (clinic_today() + timedelta(days=5)).isoformat()
    res = client.post("/doctor/availability", headers=auth_header(doc_user),
                      json={"date": day, "start_time": "11:00", "end_time": "11:30"})
    assert res.status_code == 403

    assert client.delete("/doctor/account", headers=auth_header(doc_user)).status_code == 409


def test_unknown_doctor_availability_404(client, make_patient, auth_header):
    assert client.get("/patient/doctors/999/availability",
                      headers=auth_header(make_patient())).status_code == 404
