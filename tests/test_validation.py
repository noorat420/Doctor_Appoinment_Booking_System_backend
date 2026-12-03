"""Task 9.2 — every POST/PATCH validates its input and errors share one JSON shape.

Shape: {"error": str} (+ {"fields": {field: message}} for validation errors).
Never a 500 for bad input, never internal details in the body.
"""
from datetime import date, time

import pytest

from extensions import db
from repositories.availability_repository import AvailabilityRepository

FAR_FUTURE = date(2099, 1, 5)


def assert_error_shape(res, status):
    assert res.status_code == status, (res.status_code, res.get_data(as_text=True))
    body = res.get_json()
    assert isinstance(body, dict) and isinstance(body.get("error"), str) and body["error"]
    assert set(body) <= {"error", "fields"}
    if "fields" in body:
        assert all(isinstance(k, str) and isinstance(v, str) for k, v in body["fields"].items())
    return body


@pytest.fixture
def doctor_h(make_doctor, manager_header):
    """(manager headers, a doctor to act on)."""
    _, doctor = make_doctor()
    return manager_header, doctor


@pytest.fixture
def patient_h(make_patient, auth_header):
    return auth_header(make_patient())


# ---------------------------------------------------------------- malformed bodies

JSON_ENDPOINTS = [
    # (method, url, who)
    ("POST", "/auth/register", None),
    ("POST", "/auth/login", None),
    ("POST", "/manager/doctors", "manager"),
    ("PATCH", "/manager/doctors/{doctor}", "manager"),
    ("PATCH", "/manager/doctors/{doctor}/status", "manager"),
    ("POST", "/manager/doctors/{doctor}/slots/bulk", "manager"),
    ("PATCH", "/manager/slots/{slot}", "manager"),
    ("POST", "/manager/doctors/{doctor}/slots/block-day", "manager"),
    ("POST", "/manager/appointments", "manager"),
    ("POST", "/appointments", "patient"),
]

BAD_BODIES = [
    pytest.param(dict(data="not json", content_type="text/plain"), id="text-plain"),
    pytest.param(dict(data="{broken", content_type="application/json"), id="broken-json"),
    pytest.param(dict(json=[1, 2, 3]), id="json-array"),
    pytest.param(dict(json="a string"), id="json-string"),
    pytest.param(dict(), id="no-body"),
]


@pytest.mark.parametrize("method,url,who", JSON_ENDPOINTS)
@pytest.mark.parametrize("body", BAD_BODIES)
def test_malformed_body_is_400_json(client, doctor_h, patient_h, method, url, who, body):
    headers = {"manager": doctor_h[0], "patient": patient_h}.get(who, {})
    slot = AvailabilityRepository.create(doctor_id=doctor_h[1].id, slot_date=FAR_FUTURE,
                                         start_time=time(9), end_time=time(9, 30))
    res = client.open(url.format(slot=slot.id, doctor=doctor_h[1].id), method=method, headers=headers, **body)
    assert_error_shape(res, 400)


WRONG_TYPES = [
    ("POST", "/auth/register", None, {"name": 123, "email": ["x"], "password": {"a": 1}, "role": "patient"}),
    ("POST", "/auth/login", None, {"email": 1, "password": 2}),
    ("POST", "/auth/login", None, {"email": "a@b.co", "password": ["x"]}),
    ("POST", "/manager/doctors", "manager", {"name": True, "email": 5, "password": 7,
                                             "designation": 1, "specialization": None}),
    ("PATCH", "/manager/doctors/{doctor}", "manager", {"name": 5, "designation": 1}),
    ("PATCH", "/manager/doctors/{doctor}/status", "manager", {"is_active": "yes"}),
    ("POST", "/manager/doctors/{doctor}/slots/bulk", "manager",
     {"start_date": 1, "end_date": 2, "start_time": 3, "end_time": 4, "interval_minutes": "x", "weekdays": "Mon"}),
    ("PATCH", "/manager/slots/{slot}", "manager", {"status": 1}),
    ("POST", "/manager/doctors/{doctor}/slots/block-day", "manager", {"date": 5}),
    ("POST", "/manager/appointments", "manager", {"patient_id": "abc", "slot_id": 1}),
    ("POST", "/appointments", "patient", {"slot_id": [1]}),
]


@pytest.mark.parametrize("method,url,who,payload", WRONG_TYPES)
def test_wrong_types_are_400_with_fields(client, doctor_h, patient_h, method, url, who, payload):
    headers = {"manager": doctor_h[0], "patient": patient_h}.get(who, {})
    slot = AvailabilityRepository.create(doctor_id=doctor_h[1].id, slot_date=FAR_FUTURE,
                                         start_time=time(9), end_time=time(9, 30))
    res = client.open(url.format(slot=slot.id, doctor=doctor_h[1].id), method=method, headers=headers, json=payload)
    body = assert_error_shape(res, 400)
    assert body.get("fields"), body


# ---------------------------------------------------------------- auth field rules

@pytest.mark.parametrize("payload,fields", [
    ({"name": "Al", "email": "ok@example.com", "password": "secret1"}, {"name"}),
    ({"name": "Alice", "email": "not-an-email", "password": "secret1"}, {"email"}),
    ({"name": "Alice", "email": "ok@example.com", "password": "12345"}, {"password"}),
    ({"name": "Alice", "email": "ok@example.com", "password": "x" * 129}, {"password"}),
    ({"name": "A" * 101, "email": "ok@example.com", "password": "secret1"}, {"name"}),
    ({"name": "Alice", "email": "ok@example.com", "password": "secret1", "phone": "12345"}, {"phone"}),
    ({"phone": None}, {"name", "email", "password", "phone"}),
    ({"name": "   ", "email": "  ", "password": "", "phone": " "}, {"name", "email", "password", "phone"}),
])
def test_patient_register_field_rules(client, payload, fields):
    payload = {"phone": "9876543210", **payload}
    body = assert_error_shape(client.post("/auth/register", json={**payload, "role": "patient"}), 400)
    assert set(body["fields"]) == fields


def test_register_trims_name_and_email(client):
    res = client.post("/auth/register", json={"name": "  Alice Doe ", "email": " alice@example.com ",
                                              "password": "secret1", "role": "patient",
                                              "phone": "9876543210"})
    assert res.status_code == 201
    login = client.post("/auth/login", json={"email": "alice@example.com", "password": "secret1"})
    assert login.status_code == 200 and login.get_json()["name"] == "Alice Doe"


@pytest.mark.parametrize("role", ["admin", "doctor", "manager"])
def test_register_non_patient_role_forbidden(client, role):
    res = client.post("/auth/register", json={"name": "Alice", "email": "a@b.co", "password": "secret1",
                                              "phone": "9876543210", "role": role})
    assert_error_shape(res, 403)
    from models.user import User
    assert User.query.count() == 0


def test_login_overlong_password_is_plain_401(client, make_patient):
    make_patient(email="long@example.com")
    assert_error_shape(client.post("/auth/login", json={"email": "long@example.com", "password": "x" * 500}), 401)


def test_login_missing_fields_named(client):
    body = assert_error_shape(client.post("/auth/login", json={}), 400)
    assert set(body["fields"]) == {"email", "password"}


# ---------------------------------------------------------------- doctor profile (manager-edited)

def test_doctor_profile_choices(client, doctor_h):
    h, doctor = doctor_h
    url = f"/manager/doctors/{doctor.id}"
    body = assert_error_shape(client.patch(url, json={"designation": "Wizard",
                                                      "specialization": "Alchemy"}, headers=h), 400)
    assert set(body["fields"]) == {"designation", "specialization"}
    ok = client.patch(url, json={"designation": "MD", "specialization": "Cardiologist"}, headers=h)
    assert ok.status_code == 200 and ok.get_json()["data"]["specialization"] == "Cardiologist"


def test_catalog_matches_frontend_lists():
    """utils/catalog.py must mirror frontend/src/lib/specialties.js."""
    import pathlib
    import re
    from utils.catalog import DESIGNATIONS, SPECIALIZATIONS

    js = pathlib.Path(__file__).resolve().parents[2] / "frontend" / "src" / "lib" / "specialties.js"
    if not js.exists():
        pytest.skip("frontend checkout not present")
    src = js.read_text(encoding="utf-8")

    def js_list(name):
        block = re.search(rf"export const {name} = \[(.*?)\];", src, re.S).group(1)
        return tuple(re.findall(r'"([^"]+)"', block))

    assert js_list("DESIGNATIONS") == DESIGNATIONS
    assert js_list("SPECIALIZATIONS") == SPECIALIZATIONS


# ---------------------------------------------------------------- generic errors

def test_unknown_route_is_json_404(client):
    assert assert_error_shape(client.get("/nope"), 404) == {"error": "Not found"}


def test_wrong_method_is_json_405_with_allow(client):
    res = client.delete("/auth/login")
    assert assert_error_shape(res, 405) == {"error": "Method not allowed"}
    assert "POST" in res.headers.get("Allow", "")


def test_unexpected_error_is_generic_json_500(client, monkeypatch):
    from route_handlers.auth_routehandler import AuthController

    def boom(**_):
        raise RuntimeError("secret internal detail")

    monkeypatch.setattr(AuthController, "login", staticmethod(boom))
    res = client.post("/auth/login", json={"email": "a@b.co", "password": "x"})
    body = assert_error_shape(res, 500)
    assert "secret" not in res.get_data(as_text=True)
    assert body == {"error": "Something went wrong, please try again"}


# ---------------------------------------------------------------- WhatsApp text sanitising

def test_whatsapp_text_is_single_line_per_user_value(client, make_patient, make_doctor, auth_header,
                                                     sent_whatsapp):
    user, doctor = make_doctor(name="Evil\nInjected line")
    patient = make_patient(name="Eve\t\tTabs")
    slot = AvailabilityRepository.create(doctor_id=doctor.id, slot_date=FAR_FUTURE,
                                         start_time=time(9), end_time=time(9, 30))
    h = auth_header(patient)
    appt = client.post("/appointments", json={"slot_id": slot.id}, headers=h).get_json()["appointment_id"]
    client.post(f"/appointments/{appt}/cancel", headers=h)

    assert len(sent_whatsapp) == 2  # confirmation + cancellation, patient only
    body = sent_whatsapp[0]["Body"]
    assert "Hi Eve Tabs," in body and "Dr. Evil Injected line" in body
    db.session.rollback()
