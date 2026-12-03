"""WhatsApp patient notifications (services/whatsapp_service.py + Twilio status webhook)."""
import base64
import hashlib
import hmac
import json
from datetime import date, time

import pytest

from extensions import db
from models.appointment import Appointment
from repositories.availability_repository import AvailabilityRepository
from tests.conftest import TWILIO_TEST_CONFIG
from utils.validation import ValidationError, parse_phone

CALLBACK_URL = TWILIO_TEST_CONFIG["TWILIO_STATUS_CALLBACK_URL"]
FUTURE = date(2099, 1, 5)


@pytest.fixture
def booked(client, make_patient, make_doctor, auth_header, manager_header):
    """Book one appointment; returns (booking response, patient_headers, manager_headers)."""
    def _book(phone="+919876543210", start=time(9)):
        _, doctor = make_doctor(name="Asha Rao", specialization="Cardiology")
        patient = make_patient(name="Ravi Kumar", phone=phone)
        slot = AvailabilityRepository.create(doctor_id=doctor.id, slot_date=FUTURE, start_time=start,
                                             end_time=(start.replace(minute=30)))
        ph = auth_header(patient)
        res = client.post("/appointments", json={"slot_id": slot.id}, headers=ph)
        assert res.status_code == 201
        return res.get_json(), ph, manager_header
    return _book


def _clinic_view(client, manager_headers):
    """The manager portal is where clinic staff see "patient not messaged — call them"."""
    return client.get("/manager/appointments", headers=manager_headers).get_json()["data"][0]


def _sign(params: dict, url=CALLBACK_URL, token=TWILIO_TEST_CONFIG["TWILIO_AUTH_TOKEN"]) -> str:
    payload = url + "".join(k + v for k, v in sorted(params.items()))
    return base64.b64encode(hmac.new(token.encode(), payload.encode(), hashlib.sha1).digest()).decode()


def _callback(client, params, signature=None):
    return client.post("/webhooks/twilio/status", data=params,
                       headers={"X-Twilio-Signature": signature if signature is not None else _sign(params)})


# ---------------------------------------------------------------- sending

def test_booking_sends_confirmation_to_patient_only(booked, sent_whatsapp, client):
    body, _, dh = booked()
    assert body["whatsapp_status"] == "queued"
    assert len(sent_whatsapp) == 1
    msg = sent_whatsapp[0]
    assert msg["To"] == "whatsapp:+919876543210"
    assert msg["From"] == "whatsapp:+14155238886"
    assert msg["StatusCallback"] == CALLBACK_URL
    assert "confirmed" in msg["Body"] and "Dr. Asha Rao (Cardiology)" in msg["Body"]
    assert "9:00 AM - 9:30 AM" in msg["Body"]

    view = _clinic_view(client, dh)
    assert view["patient_phone"] == "+919876543210"
    assert view["whatsapp"] == {"kind": "confirmation", "status": "queued", "error_code": None,
                                "needs_call": False}


def test_patient_without_number_is_flagged_for_a_call(booked, sent_whatsapp, client):
    body, _, dh = booked(phone=None)
    assert body["whatsapp_status"] == "no_number"
    assert sent_whatsapp == []
    assert _clinic_view(client, dh)["whatsapp"]["needs_call"] is True


def test_twilio_rejection_is_flagged(booked, sent_whatsapp, client):
    sent_whatsapp.reply = (400, {"code": 21211, "message": "Invalid 'To' Phone Number"})
    body, _, dh = booked()
    assert body["whatsapp_status"] == "failed"
    w = _clinic_view(client, dh)["whatsapp"]
    assert (w["status"], w["error_code"], w["needs_call"]) == ("failed", "21211", True)


def test_not_configured_logs_instead_of_sending(app, booked, sent_whatsapp, client):
    app.config["TWILIO_ACCOUNT_SID"] = None
    body, _, dh = booked()
    assert body["whatsapp_status"] == "not_configured"
    assert sent_whatsapp == []
    assert _clinic_view(client, dh)["whatsapp"]["needs_call"] is True


def test_approved_template_used_when_configured(app, booked, sent_whatsapp):
    app.config["TWILIO_CONFIRMATION_CONTENT_SID"] = "HXconfirm"
    booked()
    msg = sent_whatsapp[0]
    assert msg["ContentSid"] == "HXconfirm" and "Body" not in msg
    assert json.loads(msg["ContentVariables"]) == {
        "1": "Ravi Kumar", "2": "Dr. Asha Rao", "3": FUTURE.strftime("%a, %d %b %Y"), "4": "9:00 AM - 9:30 AM"}


def test_manager_cancel_messages_patient_not_doctor(booked, sent_whatsapp, client):
    body, _, dh = booked()
    sent_whatsapp.clear()
    assert client.post(f"/manager/appointments/{body['appointment_id']}/cancel", headers=dh).status_code == 200
    assert [m["To"] for m in sent_whatsapp] == ["whatsapp:+919876543210"]
    assert "cancelled by the clinic" in sent_whatsapp[0]["Body"]
    assert _clinic_view(client, dh)["whatsapp"]["kind"] == "cancellation"


# ---------------------------------------------------------------- status webhook

def _sid(appointment_id):
    db.session.expire_all()
    return db.session.get(Appointment, appointment_id).whatsapp_sid


def test_callback_not_on_whatsapp_flags_call(booked, client):
    body, _, dh = booked()
    params = {"MessageSid": _sid(body["appointment_id"]), "MessageStatus": "undelivered", "ErrorCode": "63003"}
    assert _callback(client, params).status_code == 204
    w = _clinic_view(client, dh)["whatsapp"]
    assert (w["status"], w["error_code"], w["needs_call"]) == ("failed", "63003", True)


def test_callback_statuses_never_go_backwards(booked, client):
    body, _, dh = booked()
    sid = _sid(body["appointment_id"])
    for status in ("delivered", "sent", "read", "delivered"):
        assert _callback(client, {"MessageSid": sid, "MessageStatus": status}).status_code == 204
    assert _clinic_view(client, dh)["whatsapp"]["status"] == "read"


def test_callback_rejects_bad_or_missing_signature(booked, client):
    body, _, dh = booked()
    params = {"MessageSid": _sid(body["appointment_id"]), "MessageStatus": "failed", "ErrorCode": "63003"}
    assert _callback(client, params, signature="forged").status_code == 403
    assert _callback(client, params, signature="").status_code == 403
    assert _callback(client, params, signature=_sign(params, token="wrong")).status_code == 403
    assert _clinic_view(client, dh)["whatsapp"]["status"] == "queued"


def test_callback_unknown_sid_is_acknowledged(client):
    params = {"MessageSid": "SMunknown", "MessageStatus": "delivered"}
    assert _callback(client, params).status_code == 204


# ---------------------------------------------------------------- phone numbers

@pytest.mark.parametrize("raw, expected", [
    ("9876543210", "+919876543210"),
    ("98765 43210", "+919876543210"),
    ("098765-43210", "+919876543210"),
    ("919876543210", "+919876543210"),
    ("+91 98765 43210", "+919876543210"),
    ("0091 9876543210", "+919876543210"),
    ("+44 7700 900123", "+447700900123"),
    ("+1 (202) 555-0123", "+12025550123"),
])
def test_parse_phone_normalises(raw, expected):
    assert parse_phone(raw) == expected


@pytest.mark.parametrize("raw", ["", None, 12345, "12345", "+91 12345 67890", "+9198765", "abcdefghij",
                                 "+0123456789", "+1234567890123456"])
def test_parse_phone_rejects(raw):
    with pytest.raises(ValidationError):
        parse_phone(raw)


def test_patient_registration_requires_phone(client):
    base = {"name": "New Patient", "email": "new@example.com", "password": "secret123", "role": "patient"}
    res = client.post("/auth/register", json=base)
    assert res.status_code == 400 and "phone" in res.get_json()["fields"]
    assert client.post("/auth/register", json={**base, "phone": "98765 43210"}).status_code == 201


def test_patient_can_update_phone_and_me_returns_it(client, make_patient, auth_header):
    h = auth_header(make_patient(phone=None))
    assert client.get("/auth/me", headers=h).get_json()["phone"] is None
    res = client.put("/patient/profile/phone", json={"phone": "bad"}, headers=h)
    assert res.status_code == 400 and "phone" in res.get_json()["fields"]
    res = client.put("/patient/profile/phone", json={"phone": "9876543210"}, headers=h)
    assert res.status_code == 200 and res.get_json()["phone"] == "+919876543210"
    assert client.get("/auth/me", headers=h).get_json()["phone"] == "+919876543210"


def test_doctor_cannot_use_patient_phone_endpoint(client, make_doctor, auth_header):
    user, _ = make_doctor()
    assert client.put("/patient/profile/phone", json={"phone": "9876543210"},
                      headers=auth_header(user)).status_code == 403
