"""Slot status, appointment history, and manager-controlled doctor deactivation."""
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

def test_new_slot_defaults(make_doctor, make_slot):
    _, doctor = make_doctor()
    slot = make_slot(doctor)
    assert (slot.status, slot.is_booked) == ("available", False)
    assert slot.created_at is not None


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
    assert [r.status for r in rows] == ["cancelled", "scheduled"]
    assert rows[0].cancelled_by == "patient"
    assert rows[0].cancelled_at is not None
    db.session.refresh(slot)
    assert slot.status == "booked"


def test_manager_cancel_records_who_and_reopens_slot(client, make_patient, make_doctor, make_slot,
                                                     auth_header, manager_header):
    _, doctor = make_doctor()
    slot = make_slot(doctor)
    appt_id = _book(client, auth_header(make_patient()), slot.id).get_json()["appointment_id"]
    res = client.post(f"/manager/appointments/{appt_id}/cancel", headers=manager_header)
    assert res.status_code == 200 and res.get_json()["slot_reopened"] is True
    appt = db.session.get(Appointment, appt_id)
    assert (appt.status, appt.cancelled_by, appt.booked_by) == ("cancelled", "manager", "patient")
    db.session.refresh(slot)
    assert slot.status == "available"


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
    assert Appointment.query.filter_by(slot_id=slot.id, status="scheduled").count() == 1


# ---------------- manager deactivates / reactivates a doctor ----------------

def _set_active(client, manager_header, doctor, active):
    return client.patch(f"/manager/doctors/{doctor.id}/status", json={"is_active": active},
                        headers=manager_header)


def test_deactivation_hides_doctor_and_rejects_new_bookings(client, make_patient, make_doctor, make_slot,
                                                           auth_header, manager_header, sent_whatsapp):
    doc_user, doctor = make_doctor(email="gone@example.com")
    _, other = make_doctor()
    patient = make_patient(phone="+919800000002")
    p_headers = auth_header(patient)
    free = make_slot(doctor, start=time(9))
    kept = make_slot(doctor, start=time(10), end=time(10, 30))
    appt_id = _book(client, p_headers, kept.id).get_json()["appointment_id"]
    sent_whatsapp.clear()

    res = _set_active(client, manager_header, doctor, False)
    assert res.status_code == 200
    assert res.get_json()["data"]["is_active"] is False
    assert res.get_json()["data"]["upcoming_appointments"] == 1   # manager is told what remains

    # Patients: hidden from browsing, detail and availability; booking rejected.
    listed = [d["id"] for d in client.get("/patient/doctors", headers=p_headers).get_json()["data"]]
    assert listed == [other.id]
    assert client.get(f"/patient/doctors/{doctor.id}", headers=p_headers).status_code == 404
    assert client.get(f"/patient/doctors/{doctor.id}/availability", headers=p_headers).status_code == 404
    assert _book(client, auth_header(make_patient()), free.id).status_code == 404
    # Manager booking on a patient's behalf is rejected too, with a clear reason.
    res = client.post("/manager/appointments", json={"patient_id": make_patient().id, "slot_id": free.id},
                      headers=manager_header)
    assert res.status_code == 409 and "inactive" in res.get_json()["error"]

    # Existing appointment and history untouched; nobody was messaged.
    db.session.expire_all()
    assert db.session.get(Appointment, appt_id).status == "scheduled"
    assert db.session.get(AvailabilitySlot, free.id).status == "available"
    assert db.session.get(User, doc_user.id) is not None
    assert sent_whatsapp == []
    mine = client.get("/appointments/my", headers=p_headers).get_json()["data"]
    assert [a["appointment_id"] for a in mine] == [appt_id]

    # Manager still sees the doctor (inactive) in their list.
    rows = client.get("/manager/doctors", headers=manager_header).get_json()["data"]
    assert {d["id"]: d["is_active"] for d in rows} == {doctor.id: False, other.id: True}


def test_deactivated_doctor_locked_out(client, make_doctor, auth_header, manager_header):
    doc_user, doctor = make_doctor(email="out@example.com")
    token_before = auth_header(doc_user)
    _set_active(client, manager_header, doctor, False)

    res = client.post("/auth/login", json={"email": "out@example.com", "password": TEST_PASSWORD})
    assert res.status_code == 403
    assert res.get_json() == {"error": "This account has been deactivated"}
    # wrong password still looks like any other bad login
    assert client.post("/auth/login", json={"email": "out@example.com", "password": "x"}).status_code == 401
    # a token issued before deactivation stops working for the schedule too
    assert client.get("/doctor/schedule/today", headers=token_before).status_code == 403


def test_reactivation_restores_everything(client, make_patient, make_doctor, make_slot, auth_header,
                                          manager_header):
    _, doctor = make_doctor(email="back@example.com")
    slot = make_slot(doctor)
    _set_active(client, manager_header, doctor, False)
    assert _set_active(client, manager_header, doctor, True).get_json()["data"]["is_active"] is True

    p_headers = auth_header(make_patient())
    assert [d["id"] for d in client.get("/patient/doctors", headers=p_headers).get_json()["data"]] == [doctor.id]
    assert _book(client, p_headers, slot.id).status_code == 201
    assert client.post("/auth/login", json={"email": "back@example.com", "password": TEST_PASSWORD,
                                            "portal": "doctor"}).status_code == 200


def test_status_toggle_validation(client, make_doctor, manager_header):
    _, doctor = make_doctor()
    for bad in ({}, {"is_active": "false"}, {"is_active": 0}, {"is_active": None}):
        assert client.patch(f"/manager/doctors/{doctor.id}/status", json=bad,
                            headers=manager_header).status_code == 400
    assert client.patch("/manager/doctors/999/status", json={"is_active": False},
                        headers=manager_header).status_code == 404

def test_unknown_doctor_availability_404(client, make_patient, auth_header):
    assert client.get("/patient/doctors/999/availability",
                      headers=auth_header(make_patient())).status_code == 404
