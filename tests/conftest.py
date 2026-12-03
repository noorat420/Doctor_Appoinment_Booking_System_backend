import itertools

import pytest
from flask_jwt_extended import create_access_token

from extensions import db
from factory import create_app
from repositories.doctor_repository import DoctorRepository
from repositories.user_repository import UserRepository
from utils.security import hash_password

TEST_PASSWORD = "Password123!"

_counter = itertools.count(1)

TWILIO_TEST_CONFIG = {
    "TWILIO_ACCOUNT_SID": "ACtest",
    "TWILIO_AUTH_TOKEN": "test-auth-token",
    "TWILIO_WHATSAPP_FROM": "+14155238886",
    "TWILIO_STATUS_CALLBACK_URL": "https://api.example.com/webhooks/twilio/status",
}


@pytest.fixture
def app():
    app = create_app({
        "TESTING": True,
        "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
        "JWT_SECRET_KEY": "test-jwt-secret-key-that-is-at-least-32-bytes",
        "SECRET_KEY": "test-secret",
        **TWILIO_TEST_CONFIG,
        "RATELIMIT_ENABLED": False,  # tests/test_validation.py turns it on where it's tested
    })
    with app.app_context():
        db.create_all()
        yield app
        db.session.remove()
        db.drop_all()


@pytest.fixture
def client(app):
    return app.test_client()


class _FakeTwilioResponse:
    def __init__(self, status_code, body):
        self.status_code, self._body = status_code, body

    def json(self):
        return self._body


@pytest.fixture(autouse=True)
def sent_whatsapp(monkeypatch):
    """Never hit Twilio in tests; record outgoing WhatsApp messages (the form data posted
    to Twilio) instead. Set `sent_whatsapp.reply = (status_code, body)` to simulate errors."""
    import services.whatsapp_service as wa

    class Outbox(list):
        reply = None

    outbox = Outbox()

    def fake_post(url, data, auth):
        outbox.append(data)
        if outbox.reply:
            return _FakeTwilioResponse(*outbox.reply)
        return _FakeTwilioResponse(201, {"sid": f"SM{len(outbox):032d}", "status": "queued"})

    monkeypatch.setattr(wa, "_post", fake_post)
    return outbox


@pytest.fixture
def make_patient(app):
    def _make(name="Test Patient", email=None, password=TEST_PASSWORD, phone="+919876543210"):
        email = email or f"patient{next(_counter)}@example.com"
        return UserRepository.create(name=name, email=email, phone=phone,
                                     password_hash=hash_password(password), role="patient")
    return _make


@pytest.fixture
def make_doctor(app):
    """Returns (user, doctor)."""
    def _make(name="Test Doctor", email=None, password=TEST_PASSWORD,
              specialization="General Practitioner"):
        email = email or f"doctor{next(_counter)}@example.com"
        user = UserRepository.create(name=name, email=email,
                                     password_hash=hash_password(password), role="doctor")
        doctor = DoctorRepository.create(user_id=user.id, designation="Dr.",
                                         specialization=specialization)
        return user, doctor
    return _make


@pytest.fixture
def make_manager(app):
    def _make(name="Clinic Manager", email=None, password=TEST_PASSWORD):
        email = email or f"manager{next(_counter)}@example.com"
        return UserRepository.create(name=name, email=email,
                                     password_hash=hash_password(password), role="manager")
    return _make


@pytest.fixture
def manager_header(make_manager, auth_header):
    """Authorization header for a fresh manager."""
    return auth_header(make_manager())


@pytest.fixture
def auth_header(app):
    def _header(user):
        token = create_access_token(identity=str(user.id), additional_claims={"role": user.role})
        return {"Authorization": f"Bearer {token}"}
    return _header
