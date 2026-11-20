"""3.3 Real concurrency against Postgres (SQLite ignores SELECT ... FOR UPDATE).

Skipped unless TEST_DATABASE_URL points at Postgres, e.g.:
  docker run -d --rm --name docappt-pg-test -e POSTGRES_PASSWORD=test \
      -e POSTGRES_DB=docappt_test -p 55432:5432 postgres:16-alpine
  set TEST_DATABASE_URL=postgresql://postgres:test@localhost:55432/docappt_test

The database is WIPED (public schema dropped) — never point it at a real database.
"""
import os
import threading
from collections import Counter
from datetime import time, timedelta

import pytest
import resend
import sqlalchemy as sa
from flask_jwt_extended import create_access_token

from extensions import db
from factory import create_app
from models.appointment import Appointment
from repositories.availability_repository import AvailabilityRepository
from repositories.doctor_repository import DoctorRepository
from repositories.user_repository import UserRepository
from utils.timeutils import clinic_today

PG_URL = os.getenv("TEST_DATABASE_URL") or ""
pytestmark = pytest.mark.skipif(not PG_URL.startswith("postgresql"),
                                reason="needs TEST_DATABASE_URL pointing at Postgres")

THREADS = 20


@pytest.fixture
def pg_app(monkeypatch):
    monkeypatch.setattr(resend.Emails, "send", lambda params: {"id": "test"})
    app = create_app({
        "TESTING": True,
        "SQLALCHEMY_DATABASE_URI": PG_URL,
        "SQLALCHEMY_ENGINE_OPTIONS": {"pool_size": THREADS + 5, "max_overflow": 0},
        "JWT_SECRET_KEY": "test-jwt-secret-key-that-is-at-least-32-bytes",
        "RESEND_API_KEY": "test",
        "FROM_EMAIL": "test@example.com",
    })
    with app.app_context():
        with db.engine.begin() as conn:
            conn.execute(sa.text("DROP SCHEMA public CASCADE; CREATE SCHEMA public"))
        db.create_all()
        yield app
        db.session.remove()
        db.engine.dispose()


def _user(role: str, n: int):
    return UserRepository.create(name=f"{role} {n}", email=f"{role}{n}@example.com",
                                 password_hash="x", role=role)


def _doctor(n: int):
    user = _user("doctor", n)
    return user, DoctorRepository.create(user_id=user.id, designation="Dr.", specialization="GP")


def _slot(doctor, start=time(10, 0), end=time(10, 30)):
    return AvailabilityRepository.create(doctor_id=doctor.id,
                                         slot_date=clinic_today() + timedelta(days=3),
                                         start_time=start, end_time=end)


def _headers(user):
    token = create_access_token(identity=str(user.id), additional_claims={"role": user.role})
    return {"Authorization": f"Bearer {token}"}


def _run_parallel(app, requests):
    """requests: list of (method, url, headers, json). All fire together; returns status codes."""
    barrier = threading.Barrier(len(requests))
    results = [None] * len(requests)

    def worker(i, method, url, headers, body):
        client = app.test_client()
        barrier.wait()
        results[i] = client.open(url, method=method, headers=headers, json=body).status_code

    threads = [threading.Thread(target=worker, args=(i, *r)) for i, r in enumerate(requests)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    return results


def test_many_patients_same_slot_exactly_one_wins(pg_app):
    _, doctor = _doctor(1)
    slot = _slot(doctor)
    patients = [_user("patient", i) for i in range(THREADS)]

    codes = _run_parallel(pg_app, [
        ("POST", "/appointments", _headers(p), {"slot_id": slot.id}) for p in patients
    ])

    assert Counter(codes) == {201: 1, 409: THREADS - 1}, codes
    db.session.expire_all()
    assert Appointment.query.filter_by(slot_id=slot.id).count() == 1
    db.session.refresh(slot)
    assert slot.status == "booked"


def test_one_patient_many_slots_same_time_exactly_one_wins(pg_app):
    """Different doctors, same time: the patient-row lock prevents a double booking."""
    patient = _user("patient", 1)
    slots = [_slot(_doctor(i)[1]) for i in range(10)]
    h = _headers(patient)

    codes = _run_parallel(pg_app, [("POST", "/appointments", h, {"slot_id": s.id}) for s in slots])

    assert Counter(codes) == {201: 1, 409: 9}, codes
    db.session.expire_all()
    assert Appointment.query.filter_by(patient_id=patient.id, status="booked").count() == 1


def test_concurrent_cancels_exactly_one_succeeds(pg_app):
    _, doctor = _doctor(1)
    slot = _slot(doctor)
    patient = _user("patient", 1)
    h = _headers(patient)
    appt_id = pg_app.test_client().post("/appointments", json={"slot_id": slot.id},
                                        headers=h).get_json()["appointment_id"]

    codes = _run_parallel(pg_app, [("POST", f"/appointments/{appt_id}/cancel", h, None)] * 10)

    assert Counter(codes) == {200: 1, 409: 9}, codes
    db.session.expire_all()
    db.session.refresh(slot)
    assert slot.status == "available"


BULK_WEEK = {
    "weekdays": [0, 1, 2, 3, 4], "start_time": "09:00", "end_time": "17:00",
    "interval_minutes": 30, "break_start": "13:00", "break_end": "14:00",
}


def _next_week_range():
    today = clinic_today()
    monday = today + timedelta(days=7 - today.weekday())
    return {"start_date": monday.isoformat(), "end_date": (monday + timedelta(days=4)).isoformat()}


def test_parallel_identical_bulk_requests_create_slots_once(pg_app):
    from models.availability import AvailabilitySlot
    doc_user, doctor = _doctor(1)
    body = {**BULK_WEEK, **_next_week_range()}
    h = _headers(doc_user)
    results = []

    barrier = threading.Barrier(8)

    def worker():
        client = pg_app.test_client()
        barrier.wait()
        res = client.post("/doctor/slots/bulk", json=body, headers=h)
        results.append((res.status_code, res.get_json().get("created")))

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)

    assert all(code == 201 for code, _ in results), results
    assert sum(created for _, created in results) == 70
    db.session.expire_all()
    assert AvailabilitySlot.query.filter_by(doctor_id=doctor.id).count() == 70


def test_bulk_racing_deactivation_leaves_no_open_slots(pg_app):
    from models.availability import AvailabilitySlot
    doc_user, doctor = _doctor(1)
    h = _headers(doc_user)
    body = {**BULK_WEEK, **_next_week_range()}

    codes = _run_parallel(pg_app, [
        ("POST", "/doctor/slots/bulk", h, body),
        ("DELETE", "/doctor/account", h, None),
    ])

    assert codes[1] == 200
    assert codes[0] in (201, 403), codes
    db.session.expire_all()
    assert AvailabilitySlot.query.filter_by(doctor_id=doctor.id, status="available").count() == 0


def test_rebook_race_after_cancel(pg_app):
    """After a cancel, many patients race for the reopened slot: one wins, history kept."""
    _, doctor = _doctor(1)
    slot = _slot(doctor)
    first = _user("patient", 0)
    client = pg_app.test_client()
    appt_id = client.post("/appointments", json={"slot_id": slot.id},
                          headers=_headers(first)).get_json()["appointment_id"]
    client.post(f"/appointments/{appt_id}/cancel", headers=_headers(first))

    patients = [_user("patient", i) for i in range(1, THREADS)]
    codes = _run_parallel(pg_app, [
        ("POST", "/appointments", _headers(p), {"slot_id": slot.id}) for p in patients
    ])

    assert Counter(codes) == {201: 1, 409: len(patients) - 1}, codes
    db.session.expire_all()
    statuses = Counter(a.status for a in Appointment.query.filter_by(slot_id=slot.id))
    assert statuses == {"cancelled": 1, "booked": 1}
