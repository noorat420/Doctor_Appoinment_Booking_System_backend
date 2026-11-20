"""Task 1.2 — portal-aware login, no user enumeration, doctor register endpoint."""
import pytest

from models.doctor import Doctor
from models.user import User
from tests.conftest import TEST_INVITE_CODE, TEST_PASSWORD


def _login(client, email, password=TEST_PASSWORD, **extra):
    return client.post("/auth/login", json={"email": email, "password": password, **extra})


# ---------- no enumeration ----------

def test_unknown_email_and_wrong_password_look_identical(client, make_patient):
    make_patient(email="known@example.com")
    unknown = _login(client, "nobody@example.com")
    wrong_pw = _login(client, "known@example.com", password="wrong-password")
    assert unknown.status_code == wrong_pw.status_code == 401
    assert unknown.get_json() == wrong_pw.get_json() == {"error": "Invalid email or password"}


def test_login_missing_fields_400(client):
    assert _login(client, "", "").status_code == 400


def test_login_without_body_400(client):
    res = client.post("/auth/login", data="not json", content_type="text/plain")
    assert res.status_code == 400


# ---------- portal ----------

def test_login_without_portal_still_works_for_both_roles(client, make_patient, make_doctor):
    """Backward compatible with the currently deployed frontend."""
    make_patient(email="p@example.com")
    make_doctor(email="d@example.com")
    assert _login(client, "p@example.com").status_code == 200
    assert _login(client, "d@example.com").status_code == 200


@pytest.mark.parametrize("role", ["patient", "doctor"])
def test_login_matching_portal(client, make_patient, make_doctor, role):
    if role == "patient":
        user = make_patient(name="Pat", email="pat@example.com")
    else:
        user, _ = make_doctor(name="Doc", email="doc@example.com")
    res = _login(client, user.email, portal=role)
    assert res.status_code == 200
    body = res.get_json()
    assert body["role"] == role
    assert body["name"] == user.name
    assert body["access_token"]


def test_patient_on_doctor_portal_forbidden(client, make_patient):
    make_patient(email="p2@example.com")
    res = _login(client, "p2@example.com", portal="doctor")
    assert res.status_code == 403
    assert res.get_json() == {"error": "This account cannot sign in here"}


def test_doctor_on_patient_portal_forbidden(client, make_doctor):
    make_doctor(email="d2@example.com")
    res = _login(client, "d2@example.com", portal="patient")
    assert res.status_code == 403
    assert res.get_json() == {"error": "This account cannot sign in here"}


def test_portal_mismatch_with_wrong_password_is_401_not_403(client, make_doctor):
    """Role is only revealed after the password is proven."""
    make_doctor(email="d3@example.com")
    assert _login(client, "d3@example.com", password="bad", portal="patient").status_code == 401


def test_invalid_portal_value_400(client, make_patient):
    make_patient(email="p3@example.com")
    assert _login(client, "p3@example.com", portal="admin").status_code == 400


# ---------- doctor registration ----------

DOC = {"name": "Dr New", "email": "new.doc@example.com", "password": TEST_PASSWORD}


def test_register_doctor_endpoint_creates_doctor_profile(app, client):
    res = client.post("/auth/register/doctor", json={**DOC, "invitation_code": TEST_INVITE_CODE})
    assert res.status_code == 201
    user = User.query.filter_by(email=DOC["email"]).one()
    assert user.role == "doctor"
    assert Doctor.query.filter_by(user_id=user.id).count() == 1


def test_register_doctor_endpoint_requires_code(client):
    assert client.post("/auth/register/doctor", json=DOC).status_code == 400
    res = client.post("/auth/register/doctor", json={**DOC, "invitation_code": "wrong"})
    assert res.status_code == 403
    assert User.query.filter_by(email=DOC["email"]).count() == 0


def test_register_doctor_endpoint_ignores_role_field(app, client):
    client.post("/auth/register/doctor",
                json={**DOC, "role": "patient", "invitation_code": TEST_INVITE_CODE})
    assert User.query.filter_by(email=DOC["email"]).one().role == "doctor"


def test_register_doctor_duplicate_email_409(client, make_patient):
    make_patient(email=DOC["email"])
    res = client.post("/auth/register/doctor", json={**DOC, "invitation_code": TEST_INVITE_CODE})
    assert res.status_code == 409


def test_new_doctor_can_login_on_doctor_portal(client):
    client.post("/auth/register/doctor", json={**DOC, "invitation_code": TEST_INVITE_CODE})
    assert _login(client, DOC["email"], portal="doctor").status_code == 200
    assert _login(client, DOC["email"], portal="patient").status_code == 403
