"""RBAC: every non-public route is guarded, and each role reaches only its own routes."""
from datetime import timedelta

import pytest
from flask_jwt_extended import create_access_token

from utils.decorators import roles_required

# twilio_status_callback is public but signature-checked (tests/test_whatsapp.py).
PUBLIC_ENDPOINTS = {"static", "health_check", "register", "login", "twilio_status_callback",
                    "forgot_password", "reset_password"}

PATIENT_ONLY = [
    ("GET", "/patient/doctors"),
    ("GET", "/patient/doctors/1"),
    ("GET", "/patient/doctors/1/availability"),
    ("POST", "/appointments"),
    ("GET", "/appointments/my"),
    ("POST", "/appointments/1/cancel"),
    ("PUT", "/patient/profile/phone"),
]

DOCTOR_ONLY = [
    ("GET", "/doctor/schedule/today"),
    ("GET", "/doctor/schedule"),
]

MANAGER_ONLY = [
    ("GET", "/manager/doctors"),
    ("POST", "/manager/doctors"),
    ("GET", "/manager/doctors/1"),
    ("PATCH", "/manager/doctors/1"),
    ("PATCH", "/manager/doctors/1/status"),
    ("GET", "/manager/doctors/1/slots"),
    ("POST", "/manager/doctors/1/slots/bulk"),
    ("POST", "/manager/doctors/1/slots/block-day"),
    ("GET", "/manager/doctors/1/availability"),
    ("PATCH", "/manager/slots/1"),
    ("DELETE", "/manager/slots/1"),
    ("GET", "/manager/appointments"),
    ("POST", "/manager/appointments"),
    ("POST", "/manager/appointments/1/cancel"),
    ("GET", "/manager/patients"),
]

ANY_ROLE = [
    ("GET", "/auth/me"),
]

ROUTES_BY_ROLE = {"patient": PATIENT_ONLY, "doctor": DOCTOR_ONLY, "manager": MANAGER_ONLY}

# Endpoints doctors used to have. They must stay gone: doctors are read-only, today only.
REMOVED_DOCTOR_ROUTES = [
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
    ("POST", "/auth/register/doctor"),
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


def _user_for(role, make_patient, make_doctor, make_manager):
    if role == "patient":
        return make_patient()
    if role == "doctor":
        return make_doctor()[0]
    return make_manager()


def test_route_lists_cover_every_protected_rule(app):
    """Fails if a new route is added without being classified in this file."""
    assert set(_protected_rules(app)) == set(PATIENT_ONLY + DOCTOR_ONLY + MANAGER_ONLY + ANY_ROLE)


def test_every_protected_route_requires_token(app, client):
    for method, url in _protected_rules(app):
        res = _call(client, method, url)
        assert res.status_code == 401, f"{method} {url} -> {res.status_code}"
        assert res.get_json() == {"error": "Authentication required"}


@pytest.mark.parametrize("caller", ["patient", "doctor", "manager"])
@pytest.mark.parametrize("owner", ["patient", "doctor", "manager"])
def test_role_cannot_reach_other_roles_routes(client, make_patient, make_doctor, make_manager,
                                              auth_header, caller, owner):
    if caller == owner:
        pytest.skip("own routes")
    headers = auth_header(_user_for(caller, make_patient, make_doctor, make_manager))
    for method, url in ROUTES_BY_ROLE[owner]:
        res = _call(client, method, url, headers)
        assert res.status_code == 403, f"{caller} -> {method} {url}: {res.status_code}"
        assert res.get_json() == {"error": "Forbidden"}


@pytest.mark.parametrize("role", ["patient", "doctor", "manager"])
def test_own_routes_pass_the_guard(client, make_patient, make_doctor, make_manager, auth_header, role):
    """Reaching the controller (anything but 401/403) proves the guard let the role through."""
    headers = auth_header(_user_for(role, make_patient, make_doctor, make_manager))
    for method, url in ROUTES_BY_ROLE[role] + ANY_ROLE:
        res = _call(client, method, url, headers)
        assert res.status_code not in (401, 403), f"{role} -> {method} {url}: {res.status_code}"


@pytest.mark.parametrize("method,url", REMOVED_DOCTOR_ROUTES)
def test_old_doctor_write_routes_are_gone(client, make_doctor, auth_header, method, url):
    user, _ = make_doctor()
    res = _call(client, method, url, auth_header(user))
    assert res.status_code in (404, 405), f"{method} {url} -> {res.status_code}"


def test_token_without_role_claim_forbidden(app, client, make_patient):
    token = create_access_token(identity=str(make_patient().id))
    res = client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert res.status_code == 403


def test_forged_role_claim_is_still_checked_per_route(app, client, make_patient):
    """A token claiming an unknown role gets nowhere."""
    token = create_access_token(identity=str(make_patient().id), additional_claims={"role": "admin"})
    headers = {"Authorization": f"Bearer {token}"}
    for method, url in PATIENT_ONLY + DOCTOR_ONLY + MANAGER_ONLY + ANY_ROLE:
        assert _call(client, method, url, headers).status_code == 403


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
