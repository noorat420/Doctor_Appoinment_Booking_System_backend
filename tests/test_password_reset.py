"""Forgot password via WhatsApp code (services/password_reset.py), for every role."""
import re
from datetime import timedelta

import pytest

from extensions import db
from services import password_reset
from tests.conftest import TEST_PASSWORD
from utils import timeutils

NEW_PASSWORD = "brand-new-pass"


def _forgot(client, email, portal):
    return client.post("/auth/password/forgot", json={"email": email, "portal": portal})


def _reset(client, email, portal, code, password=NEW_PASSWORD):
    return client.post("/auth/password/reset",
                       json={"email": email, "portal": portal, "code": code, "password": password})


def _login(client, email, password, portal):
    return client.post("/auth/login", json={"email": email, "password": password, "portal": portal})


def _code(msg) -> str:
    return re.search(r"\b(\d{6})\b", msg["Body"]).group(1)


@pytest.fixture
def accounts(make_patient, make_doctor, make_manager):
    patient = make_patient(phone="+919876543210")
    doc_user, _ = make_doctor()
    doc_user.phone = "+919812345678"
    manager = make_manager()
    manager.phone = "+919800000001"
    db.session.commit()
    return {"patient": patient, "doctor": doc_user, "manager": manager}


@pytest.mark.parametrize("role", ["patient", "doctor", "manager"])
def test_every_role_can_reset_via_whatsapp(client, accounts, sent_whatsapp, role):
    user = accounts[role]
    res = _forgot(client, user.email, role)
    assert res.status_code == 200 and res.get_json()["message"] == password_reset.GENERIC_SENT

    assert len(sent_whatsapp) == 1
    msg = sent_whatsapp[0]
    assert msg["To"] == f"whatsapp:{user.phone}"
    assert "StatusCallback" not in msg
    code = _code(msg)
    assert user.reset_code_hash and code not in user.reset_code_hash  # only a hash is stored

    assert _reset(client, user.email, role, code).status_code == 200
    assert _login(client, user.email, TEST_PASSWORD, role).status_code == 401
    assert _login(client, user.email, NEW_PASSWORD, role).status_code == 200
    # one-time: the same code can't be used again
    assert _reset(client, user.email, role, code, "another-pass").status_code == 400


def test_generic_answer_never_reveals_accounts(client, accounts, sent_whatsapp, make_patient):
    no_phone = make_patient(phone=None)
    cases = [
        ("nobody@example.com", "patient"),            # unknown email
        (accounts["doctor"].email, "patient"),         # wrong portal
        (no_phone.email, "patient"),                   # no WhatsApp number
    ]
    for email, portal in cases:
        res = _forgot(client, email, portal)
        assert res.status_code == 200 and res.get_json()["message"] == password_reset.GENERIC_SENT
    assert sent_whatsapp == []


def test_deactivated_doctor_gets_no_code(client, accounts, sent_whatsapp):
    accounts["doctor"].doctor_profile[0].is_active = False
    db.session.commit()
    assert _forgot(client, accounts["doctor"].email, "doctor").status_code == 200
    assert sent_whatsapp == []


def test_wrong_codes_burn_after_max_attempts(client, accounts, sent_whatsapp):
    p = accounts["patient"]
    _forgot(client, p.email, "patient")
    code = _code(sent_whatsapp[0])
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(password_reset.MAX_ATTEMPTS - 1):
        res = _reset(client, p.email, "patient", wrong)
        assert res.status_code == 400 and res.get_json()["fields"]["code"] == password_reset.INVALID_CODE
    res = _reset(client, p.email, "patient", wrong)
    assert res.get_json()["error"] == password_reset.TOO_MANY
    # even the right code is dead now
    assert _reset(client, p.email, "patient", code).status_code == 400
    assert _login(client, p.email, TEST_PASSWORD, "patient").status_code == 200


def test_code_expires(client, accounts, sent_whatsapp, monkeypatch):
    p = accounts["patient"]
    _forgot(client, p.email, "patient")
    code = _code(sent_whatsapp[0])
    later = timeutils.utcnow() + password_reset.CODE_TTL + timedelta(seconds=1)
    monkeypatch.setattr(password_reset, "utcnow", lambda: later)
    res = _reset(client, p.email, "patient", code)
    assert res.status_code == 400 and res.get_json()["error"] == password_reset.INVALID_CODE


def test_resend_cooldown_then_new_code_replaces_old(client, accounts, sent_whatsapp, monkeypatch):
    p = accounts["patient"]
    _forgot(client, p.email, "patient")
    _forgot(client, p.email, "patient")             # within the cooldown: ignored
    assert len(sent_whatsapp) == 1
    first = _code(sent_whatsapp[0])

    later = timeutils.utcnow() + password_reset.RESEND_COOLDOWN + timedelta(seconds=1)
    monkeypatch.setattr(password_reset, "utcnow", lambda: later)
    _forgot(client, p.email, "patient")
    assert len(sent_whatsapp) == 2
    second = _code(sent_whatsapp[1])
    if first != second:
        assert _reset(client, p.email, "patient", first).status_code == 400
    assert _reset(client, p.email, "patient", second).status_code == 200


def test_reset_validation(client, accounts):
    res = client.post("/auth/password/reset", json={"email": "bad", "code": "12ab", "password": "1"})
    assert res.status_code == 400
    assert set(res.get_json()["fields"]) == {"email", "code", "password"}
    res = _forgot(client, "x@example.com", "admin")
    assert res.status_code == 400 and "portal" in res.get_json()["fields"]


def test_manager_can_set_doctor_phone(client, manager_header):
    body = {"name": "Dr Phone", "email": "phone@example.com", "password": "secret12",
            "designation": "MD", "specialization": "Cardiologist", "phone": "98123 45678"}
    data = client.post("/manager/doctors", json=body, headers=manager_header).get_json()["data"]
    assert data["phone"] == "+919812345678"
    url = f"/manager/doctors/{data['id']}"
    assert client.patch(url, json={"phone": "123"}, headers=manager_header).status_code == 400
    assert client.patch(url, json={"phone": ""}, headers=manager_header).get_json()["data"]["phone"] is None
