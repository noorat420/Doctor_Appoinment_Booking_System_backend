"""Task 1.1 — @roles_required on every non-public route."""
from datetime import timedelta

import pytest
from flask_jwt_extended import create_access_token

from utils.decorators import roles_required

# twilio_status_callback is public but signature-checked (tests/test_whatsapp.py).
PUBLIC_ENDPOINTS = {"static", "health_check", "register", "register_doctor", "login",
                    "twilio_status_callback"}

DOCTOR_ONLY = [
    ("GET", "/doctor/dashboard"),
    ("GET", "/doctor/profile"),
    ("POST", "/doctor/profile"),
    ("DELETE", "/doctor/account"),
    ("POST", "/doctor/availability"),
    ("GET", "/appointments/doctor"),
    ("GET", "/doctor/slots"),
    ("POST", "/doctor/slots/bulk"),
    ("PATCH", "/doctor/slots/1"),
    ("DELETE", "/doctor/slots/1"),
    ("POST", "/doctor/slots/block-day"),
]

PATIENT_ONLY = [
    ("GET", "/patient/dashboard"),
    ("GET", "/patient/doctors"),
    ("GET", "/patient/doctors/1"),
    ("GET", "/patient/doctors/1/availability"),
    ("POST", "/appointments"),
    ("GET", "/appointments/my"),
    ("PUT", "/patient/profile/phone"),
]

ANY_ROLE = [
    ("GET", "/auth/me"),
    ("POST", "/appointments/1/cancel"),
]


def _call(client, method, url, headers=None):
    return client.open(url, method=method, headers=headers or {}, json={})


def _protected_rules(app):
    for rule in app.url_map.iter_rules():
        if rule.endpoint in PUBLIC_ENDPOINTS:
            continue
        url = (rule.rule.replace("<int:doctor_id>", "1").replace("<int:appointment_id>", "1")
               .replace("<int:slot_id>", "1"))
        for method in rule.methods - {"HEAD", "OPTIONS"}:
            yield method, url


def test_route_lists_cover_every_protected_rule(app):
    """Fails if a new route is added without being classified in this file."""
    assert set(_protected_rules(app)) == set(DOCTOR_ONLY + PATIENT_ONLY + ANY_ROLE)


def test_every_protected_route_requires_token(app, client):
    for method, url in _protected_rules(app):
        res = _call(client, method, url)
        assert res.status_code == 401, f"{method} {url} -> {res.status_code}"
        assert res.get_json() == {"error": "Authentication required"}


@pytest.mark.parametrize("method,url", DOCTOR_ONLY)
def test_patient_token_forbidden_on_doctor_routes(client, make_patient, auth_header, method, url):
    res = _call(client, method, url, auth_header(make_patient()))
    assert res.status_code == 403
    assert res.get_json() == {"error": "Forbidden"}


@pytest.mark.parametrize("method,url", PATIENT_ONLY)
def test_doctor_token_forbidden_on_patient_routes(client, make_doctor, auth_header, method, url):
    user, _ = make_doctor()
    res = _call(client, method, url, auth_header(user))
    assert res.status_code == 403
    assert res.get_json() == {"error": "Forbidden"}


def test_any_role_routes_accept_both_roles(client, make_patient, make_doctor, auth_header):
    doctor_user, _ = make_doctor()
    for user in (make_patient(), doctor_user):
        assert client.get("/auth/me", headers=auth_header(user)).status_code == 200
        # appointment 1 doesn't exist: passing the role guard means we reach the controller (404).
        res = client.post("/appointments/1/cancel", headers=auth_header(user))
        assert res.status_code == 404


def test_token_without_role_claim_forbidden(app, client, make_patient):
    token = create_access_token(identity=str(make_patient().id))
    res = client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert res.status_code == 403


def test_expired_token_401(app, client, make_patient):
    user = make_patient()
    token = create_access_token(identity=str(user.id), additional_claims={"role": "patient"},
                                expires_delta=timedelta(seconds=-1))
    res = client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert res.status_code == 401
    assert "expired" in res.get_json()["error"].lower()


def test_invalid_token_401(client):
    res = client.get("/auth/me", headers={"Authorization": "Bearer not.a.jwt"})
    assert res.status_code == 401
    assert res.get_json() == {"error": "Invalid token"}


def test_roles_required_rejects_bad_config():
    with pytest.raises(ValueError):
        roles_required()
    with pytest.raises(ValueError):
        roles_required("admin")
