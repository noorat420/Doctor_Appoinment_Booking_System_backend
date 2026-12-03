from tests.conftest import TEST_PASSWORD


def test_health(client):
    res = client.get("/health")
    assert res.status_code == 200
    assert res.get_json() == {"status": "ok"}


def test_register_patient(client):
    res = client.post("/auth/register", json={
        "name": "Alice", "email": "alice@example.com",
        "password": TEST_PASSWORD, "role": "patient", "phone": "9876543210",
    })
    assert res.status_code == 201


def test_register_duplicate_email_conflicts(client, make_patient):
    make_patient(email="dup@example.com")
    res = client.post("/auth/register", json={
        "name": "Dup", "email": "dup@example.com",
        "password": TEST_PASSWORD, "role": "patient", "phone": "9876543210",
    })
    assert res.status_code == 409


def test_doctors_and_managers_cannot_self_register(client):
    base = {"name": "Dr Bob", "email": "bob@example.com", "password": TEST_PASSWORD, "phone": "9876543210"}
    for role in ("doctor", "manager"):
        assert client.post("/auth/register", json={**base, "role": role}).status_code == 403
    assert client.post("/auth/register/doctor", json=base).status_code == 404

def test_login_returns_token_with_role(client, make_patient):
    user = make_patient(email="login@example.com")
    res = client.post("/auth/login", json={"email": "login@example.com", "password": TEST_PASSWORD})
    assert res.status_code == 200
    token = res.get_json()["access_token"]

    me = client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.get_json()["id"] == user.id
    assert me.get_json()["role"] == "patient"


def test_login_wrong_password_rejected(client, make_patient):
    make_patient(email="wrongpw@example.com")
    res = client.post("/auth/login", json={"email": "wrongpw@example.com", "password": "nope"})
    assert res.status_code == 401


def test_fixtures_auth_header(client, make_doctor, auth_header):
    user, _ = make_doctor()
    res = client.get("/doctor/schedule/today", headers=auth_header(user))
    assert res.status_code == 200
    assert res.get_json()["data"]["doctor"]["specialization"] == "General Practitioner"
