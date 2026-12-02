"""Task 9.3 — rate limits on login, signup and booking (Flask-Limiter, memory storage)."""
from datetime import date, time

import pytest

from extensions import db
from factory import create_app
from repositories.availability_repository import AvailabilityRepository
from tests.conftest import TEST_INVITE_CODE, TEST_PASSWORD

LIMITS = {
    "RATELIMIT_ENABLED": True,
    "RATELIMIT_LOGIN": "3 per minute",
    "RATELIMIT_REGISTER": "2 per hour",
    "RATELIMIT_BOOKING": "2 per minute",
}


def _make_app(**extra):
    # Each app gets its own Limiter + memory storage, so every test starts from zero.
    return create_app({
        "TESTING": True,
        "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
        "JWT_SECRET_KEY": "test-jwt-secret-key-that-is-at-least-32-bytes",
        "SECRET_KEY": "test-secret",
        "DOCTOR_INVITATION_CODE": TEST_INVITE_CODE,
        **LIMITS,
        **extra,
    })


@pytest.fixture
def app():
    """Overrides conftest's app: limits ON (and tiny) for this module only."""
    app = _make_app()
    with app.app_context():
        db.create_all()
        yield app
        db.session.remove()
        db.drop_all()


def _login(client, email, password, **kw):
    return client.post("/auth/login", json={"email": email, "password": password}, **kw)


def test_failed_logins_are_limited_with_json_429(client, make_patient):
    make_patient(email="p@example.com")
    for _ in range(3):
        assert _login(client, "p@example.com", "wrong").status_code == 401
    res = _login(client, "p@example.com", "wrong")
    assert res.status_code == 429
    assert res.get_json() == {"error": "Too many attempts. Please wait a minute and try again."}
    assert int(res.headers["Retry-After"]) > 0
    # Even the right password is refused until the window passes.
    assert _login(client, "p@example.com", TEST_PASSWORD).status_code == 429


def test_successful_logins_do_not_count(client, make_patient):
    make_patient(email="ok@example.com")
    for _ in range(6):
        assert _login(client, "ok@example.com", TEST_PASSWORD).status_code == 200


def test_signup_limited_including_doctor_code_guessing(client):
    for i in range(2):
        res = client.post("/auth/register/doctor", json={"name": "Dr Guess", "email": f"g{i}@example.com",
                                                         "password": "secret1", "invitation_code": f"try{i}"})
        assert res.status_code == 403
    res = client.post("/auth/register/doctor", json={"name": "Dr Guess", "email": "g9@example.com",
                                                     "password": "secret1", "invitation_code": TEST_INVITE_CODE})
    assert res.status_code == 429


def test_booking_limited_per_user(client, make_patient, make_doctor, auth_header):
    _, doctor = make_doctor()
    slots = [AvailabilityRepository.create(doctor_id=doctor.id, slot_date=date(2099, 1, 5),
                                           start_time=time(9 + i), end_time=time(9 + i, 30)) for i in range(4)]
    alice, bob = auth_header(make_patient()), auth_header(make_patient())

    assert client.post("/appointments", json={"slot_id": slots[0].id}, headers=alice).status_code == 201
    assert client.post("/appointments", json={"slot_id": slots[1].id}, headers=alice).status_code == 201
    assert client.post("/appointments", json={"slot_id": slots[2].id}, headers=alice).status_code == 429
    # Another patient (same IP in tests) has their own budget.
    assert client.post("/appointments", json={"slot_id": slots[3].id}, headers=bob).status_code == 201


def test_forwarded_for_ignored_without_trusted_proxy(client, make_patient):
    make_patient(email="x@example.com")
    for i in range(3):
        _login(client, "x@example.com", "wrong", headers={"X-Forwarded-For": f"10.0.0.{i}"})
    # Spoofed header didn't buy new buckets.
    assert _login(client, "x@example.com", "wrong", headers={"X-Forwarded-For": "10.0.0.99"}).status_code == 429


def test_forwarded_for_used_behind_one_trusted_proxy():
    app = _make_app(TRUSTED_PROXY_HOPS=1)
    with app.app_context():
        db.create_all()
        client = app.test_client()
        for _ in range(3):
            _login(client, "nobody@example.com", "wrong", headers={"X-Forwarded-For": "203.0.113.1"})
        assert _login(client, "nobody@example.com", "wrong",
                      headers={"X-Forwarded-For": "203.0.113.1"}).status_code == 429
        # A different real client (per the proxy) is unaffected.
        assert _login(client, "nobody@example.com", "wrong",
                      headers={"X-Forwarded-For": "203.0.113.2"}).status_code == 401
        db.session.remove()
        db.drop_all()
