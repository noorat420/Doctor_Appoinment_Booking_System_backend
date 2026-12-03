"""Manager role: doctor profiles, booking on behalf of patients, master appointment list,
plus the doctor's read-only "today" schedule and the operator CLI commands.

Clock frozen at Saturday 2030-06-15 12:00 clinic time (Asia/Kolkata) unless a test says otherwise.
"""
from datetime import date, datetime, time, timedelta, timezone

import pytest

import utils.timeutils as timeutils
from extensions import db
from models.appointment import Appointment
from models.availability import AvailabilitySlot
from models.user import User
from repositories.availability_repository import AvailabilityRepository
from tests.conftest import TEST_PASSWORD

TODAY = date(2030, 6, 15)
NOW_UTC = datetime(2030, 6, 15, 6, 30, tzinfo=timezone.utc)   # 12:00 IST


@pytest.fixture(autouse=True)
def frozen_clock(monkeypatch):
    monkeypatch.setattr(timeutils, "utcnow", lambda: NOW_UTC)


@pytest.fixture
def slot(app):
    def _make(doctor, day=TODAY + timedelta(days=2), start=time(10), minutes=30):
        end = (datetime.combine(day, start) + timedelta(minutes=minutes)).time()
        return AvailabilityRepository.create(doctor_id=doctor.id, slot_date=day, start_time=start, end_time=end)
    return _make


def seed_appt(doctor, patient, s, status="scheduled", cancelled_by=None):
    """Insert directly (past/today slots can't be booked through the API)."""
    s.status = "available" if status == "cancelled" else "booked"
    a = Appointment(doctor_id=doctor.id, patient_id=patient.id, slot_id=s.id, status=status,
                    booked_by="patient", cancelled_by=cancelled_by)
    db.session.add(a)
    db.session.commit()
    return a


NEW_DOC = {"name": "Dr Meera Shah", "email": "meera@example.com", "password": "secret12",
           "designation": "MD", "specialization": "Cardiologist"}


# ======================= doctor profiles =======================

def test_create_doctor(client, manager_header):
    res = client.post("/manager/doctors", json=NEW_DOC, headers=manager_header)
    assert res.status_code == 201
    data = res.get_json()["data"]
    assert {k: data[k] for k in ("name", "email", "designation", "specialization", "is_active")} == {
        "name": "Dr Meera Shah", "email": "meera@example.com", "designation": "MD",
        "specialization": "Cardiologist", "is_active": True}
    assert "password" not in str(res.get_json())
    assert User.query.filter_by(email="meera@example.com").one().role == "doctor"


def test_doctor_qualifications_and_about(client, manager_header, make_patient, auth_header):
    body = {**NEW_DOC, "qualifications": "  MBBS, MD (Cardiology)  ", "about": "15 years in cardiac care."}
    data = client.post("/manager/doctors", json=body, headers=manager_header).get_json()["data"]
    assert (data["qualifications"], data["about"]) == ("MBBS, MD (Cardiology)", "15 years in cardiac care.")
    url = f"/manager/doctors/{data['id']}"

    # patients see both on the doctor page
    ph = auth_header(make_patient())
    shown = client.get(f"/patient/doctors/{data['id']}", headers=ph).get_json()["data"]
    assert shown["qualifications"] == "MBBS, MD (Cardiology)" and shown["about"] == "15 years in cardiac care."

    # absent = unchanged, blank = cleared, too long = 400
    assert client.patch(url, json={"name": "Dr Meera S"}, headers=manager_header).get_json()["data"]["about"]
    cleared = client.patch(url, json={"about": "  ", "qualifications": None}, headers=manager_header)
    assert (cleared.get_json()["data"]["about"], cleared.get_json()["data"]["qualifications"]) == (None, None)
    res = client.patch(url, json={"about": "x" * 1001, "qualifications": "y" * 256}, headers=manager_header)
    assert res.status_code == 400 and set(res.get_json()["fields"]) == {"about", "qualifications"}


def test_create_doctor_validation_reports_every_field(client, manager_header):
    res = client.post("/manager/doctors", json={"name": "A", "email": "nope", "password": "1",
                                                "designation": "Wizard"}, headers=manager_header)
    assert res.status_code == 400
    assert set(res.get_json()["fields"]) == {"name", "email", "password", "designation", "specialization"}
    assert User.query.count() == 1  # just the manager


def test_create_doctor_duplicate_email_409(client, manager_header, make_patient):
    make_patient(email="meera@example.com")
    res = client.post("/manager/doctors", json=NEW_DOC, headers=manager_header)
    assert res.status_code == 409 and "email" in res.get_json()["fields"]


def test_update_doctor_partial_and_password_reset(client, manager_header, make_doctor):
    _, doctor = make_doctor(name="Dr Old", email="old@example.com")
    url = f"/manager/doctors/{doctor.id}"
    res = client.patch(url, json={"name": "Dr New Name", "specialization": "Neurologist"}, headers=manager_header)
    assert res.status_code == 200
    data = res.get_json()["data"]
    assert (data["name"], data["specialization"], data["designation"], data["email"]) == (
        "Dr New Name", "Neurologist", "Dr.", "old@example.com")

    # blank password = unchanged; a value resets it
    assert client.patch(url, json={"password": ""}, headers=manager_header).status_code == 200
    assert client.post("/auth/login", json={"email": "old@example.com", "password": TEST_PASSWORD,
                                            "portal": "doctor"}).status_code == 200
    assert client.patch(url, json={"password": "brandnew1"}, headers=manager_header).status_code == 200
    assert client.post("/auth/login", json={"email": "old@example.com", "password": "brandnew1",
                                            "portal": "doctor"}).status_code == 200


def test_update_doctor_email_conflict_and_404(client, manager_header, make_doctor, make_patient):
    _, doctor = make_doctor(email="mine@example.com")
    make_patient(email="taken@example.com")
    url = f"/manager/doctors/{doctor.id}"
    assert client.patch(url, json={"email": "taken@example.com"}, headers=manager_header).status_code == 409
    assert client.patch(url, json={"email": "mine@example.com"}, headers=manager_header).status_code == 200
    assert client.patch("/manager/doctors/999", json={"name": "Nobody"}, headers=manager_header).status_code == 404


def test_list_doctors_includes_inactive_and_filters(client, manager_header, make_doctor):
    _, a = make_doctor(name="Anil Active", specialization="Dentist")
    _, b = make_doctor(name="Bina Inactive")
    client.patch(f"/manager/doctors/{b.id}/status", json={"is_active": False}, headers=manager_header)

    def ids(**params):
        res = client.get("/manager/doctors", query_string=params, headers=manager_header)
        return [d["id"] for d in res.get_json()["data"]]

    assert ids() == [a.id, b.id]
    assert ids(status="active") == [a.id]
    assert ids(status="inactive") == [b.id]
    assert ids(q="dent") == [a.id]
    assert client.get("/manager/doctors", query_string={"status": "x"}, headers=manager_header).status_code == 400


def test_get_doctor_reports_upcoming(client, manager_header, make_doctor, make_patient, slot):
    _, doctor = make_doctor()
    p = make_patient()
    seed_appt(doctor, p, slot(doctor))                                      # upcoming
    seed_appt(doctor, p, slot(doctor, day=TODAY - timedelta(days=1)))       # ended
    seed_appt(doctor, p, slot(doctor, start=time(11)), status="cancelled", cancelled_by="patient")
    data = client.get(f"/manager/doctors/{doctor.id}", headers=manager_header).get_json()["data"]
    assert data["upcoming_appointments"] == 1


# ======================= booking on behalf of a patient =======================

def test_manager_books_for_patient(client, manager_header, make_doctor, make_patient, auth_header,
                                   slot, sent_whatsapp):
    _, doctor = make_doctor()
    patient = make_patient(phone="+919800000003")
    s = slot(doctor)
    res = client.post("/manager/appointments", json={"patient_id": patient.id, "slot_id": s.id},
                      headers=manager_header)
    assert res.status_code == 201
    appt = db.session.get(Appointment, res.get_json()["appointment_id"])
    assert (appt.status, appt.booked_by, appt.patient_id) == ("scheduled", "manager", patient.id)
    assert db.session.get(AvailabilitySlot, s.id).status == "booked"
    assert [m["To"] for m in sent_whatsapp] == ["whatsapp:+919800000003"]   # patient told

    mine = client.get("/appointments/my", headers=auth_header(patient)).get_json()["data"]
    assert [(a["appointment_id"], a["status"], a["can_cancel"]) for a in mine] == [(appt.id, "scheduled", True)]


def test_manager_booking_rules(client, manager_header, make_doctor, make_patient, make_manager, slot):
    doc_user, doctor = make_doctor()
    patient = make_patient()
    s, same_time = slot(doctor), slot(make_doctor()[1])

    def book(**body):
        return client.post("/manager/appointments", json=body, headers=manager_header)

    assert book(slot_id=s.id).status_code == 400                                   # no patient
    assert book(patient_id=9999, slot_id=s.id).status_code == 404
    assert book(patient_id=doc_user.id, slot_id=s.id).status_code == 404           # not a patient
    assert book(patient_id=make_manager().id, slot_id=s.id).status_code == 404
    assert book(patient_id=patient.id, slot_id=9999).status_code == 404
    assert book(patient_id=patient.id, slot_id=s.id).status_code == 201
    assert book(patient_id=make_patient().id, slot_id=s.id).status_code == 409    # taken
    res = book(patient_id=patient.id, slot_id=same_time.id)
    assert res.status_code == 409 and "patient already has" in res.get_json()["error"]
    past = slot(doctor, day=TODAY, start=time(11))
    assert book(patient_id=patient.id, slot_id=past.id).status_code == 400


def test_manager_availability_matches_patient_view(client, manager_header, make_doctor, make_patient,
                                                   auth_header, slot):
    _, doctor = make_doctor()
    free = slot(doctor)
    slot(doctor, day=TODAY, start=time(9))   # already started
    m = client.get(f"/manager/doctors/{doctor.id}/availability", headers=manager_header).get_json()["data"]
    p = client.get(f"/patient/doctors/{doctor.id}/availability",
                   headers=auth_header(make_patient())).get_json()["data"]
    assert m == p and [x["slot_id"] for x in m] == [free.id]


def test_search_patients(client, manager_header, make_patient, make_doctor):
    a = make_patient(name="Ravi Kumar", email="ravi@example.com", phone="+919811111111")
    make_patient(name="Sita Devi", email="sita@example.com")
    make_doctor(name="Ravi Doctor")
    def names(q):
        res = client.get("/manager/patients", query_string={"q": q}, headers=manager_header)
        return [p["name"] for p in res.get_json()["data"]]
    assert names("ravi") == ["Ravi Kumar"]        # doctors never appear
    assert names("9811111") == ["Ravi Kumar"]
    assert names("") == ["Ravi Kumar", "Sita Devi"]
    assert client.get("/manager/patients", query_string={"q": "ravi"},
                      headers=manager_header).get_json()["data"][0]["id"] == a.id


# ======================= master appointment list =======================

@pytest.fixture
def scenario(make_doctor, make_patient, slot):
    _, d1 = make_doctor(name="Dr One")
    _, d2 = make_doctor(name="Dr Two")
    p = make_patient(name="Pat")
    appts = {
        "past": seed_appt(d1, p, slot(d1, day=TODAY - timedelta(days=1))),             # reported completed
        "stored_done": seed_appt(d1, p, slot(d1, day=TODAY - timedelta(days=2)), status="completed"),
        "later_today": seed_appt(d1, p, slot(d1, day=TODAY, start=time(15))),
        "future_d2": seed_appt(d2, p, slot(d2)),
        "cancelled": seed_appt(d2, p, slot(d2, start=time(11)), status="cancelled", cancelled_by="manager"),
    }
    return d1, d2, appts


def _ids(client, h, **params):
    res = client.get("/manager/appointments", query_string=params, headers=h)
    assert res.status_code == 200, res.get_json()
    return [a["appointment_id"] for a in res.get_json()["data"]]


def test_master_list_filters(client, manager_header, scenario):
    d1, d2, a = scenario
    h = manager_header
    by = lambda *keys: [a[k].id for k in keys]
    assert _ids(client, h) == by("stored_done", "past", "later_today", "future_d2", "cancelled")
    assert _ids(client, h, doctor_id=d2.id) == by("future_d2", "cancelled")
    assert _ids(client, h, date=TODAY.isoformat()) == by("later_today")
    assert _ids(client, h, status="scheduled") == by("later_today", "future_d2")
    assert _ids(client, h, status="completed") == by("stored_done", "past")
    assert _ids(client, h, status="cancelled") == by("cancelled")
    assert _ids(client, h, doctor_id=d1.id, status="scheduled") == by("later_today")
    assert _ids(client, h, **{"from": TODAY.isoformat(), "to": (TODAY + timedelta(days=2)).isoformat()}) == \
        by("later_today", "future_d2", "cancelled")


def test_master_list_reports_effective_status_and_details(client, manager_header, scenario):
    _, _, a = scenario
    rows = {r["appointment_id"]: r for r in
            client.get("/manager/appointments", headers=manager_header).get_json()["data"]}
    assert rows[a["past"].id]["status"] == "completed"
    assert rows[a["cancelled"].id]["cancelled_by"] == "manager"
    r = rows[a["future_d2"].id]
    assert (r["doctor_name"], r["patient_name"], r["status"], r["doctor_active"]) == (
        "Dr Two", "Pat", "scheduled", True)


def test_master_list_pagination_and_validation(client, manager_header, scenario):
    res = client.get("/manager/appointments", query_string={"limit": 2, "page": 2}, headers=manager_header)
    body = res.get_json()
    assert (len(body["data"]), body["total"], body["total_pages"], body["page"]) == (2, 5, 3, 2)
    for bad in ({"status": "booked"}, {"date": "15-06-2030"}, {"doctor_id": "x"}, {"limit": 500},
                {"from": "2030-06-20", "to": "2030-06-10"}):
        assert client.get("/manager/appointments", query_string=bad, headers=manager_header).status_code == 400


def test_manager_can_cancel_any_upcoming(client, manager_header, scenario):
    _, _, a = scenario
    for key in ("later_today", "future_d2"):
        assert client.post(f"/manager/appointments/{a[key].id}/cancel", headers=manager_header).status_code == 200
    assert client.post(f"/manager/appointments/{a['cancelled'].id}/cancel", headers=manager_header).status_code == 409
    assert client.post("/manager/appointments/999/cancel", headers=manager_header).status_code == 404


# ======================= doctor: today only, read-only =======================

def test_doctor_sees_only_own_today_in_order(client, make_doctor, make_patient, auth_header, slot):
    doc_user, doctor = make_doctor(name="Dr Today")
    _, other = make_doctor()
    p1, p2 = make_patient(name="Early Bird"), make_patient(name="Late Riser")
    late = seed_appt(doctor, p2, slot(doctor, day=TODAY, start=time(16)))
    early = seed_appt(doctor, p1, slot(doctor, day=TODAY, start=time(9)))           # already over
    seed_appt(doctor, p1, slot(doctor, day=TODAY, start=time(13)), status="cancelled", cancelled_by="patient")
    seed_appt(doctor, p1, slot(doctor, day=TODAY - timedelta(days=1)))              # yesterday
    seed_appt(doctor, p1, slot(doctor, day=TODAY + timedelta(days=1)))              # tomorrow
    seed_appt(other, p1, slot(other, day=TODAY, start=time(10)))                    # other doctor
    slot(doctor, day=TODAY, start=time(17))                                         # unbooked slot

    res = client.get("/doctor/schedule/today", headers=auth_header(doc_user))
    assert res.status_code == 200
    data = res.get_json()["data"]
    assert data["date"] == "2030-06-15"
    assert data["appointments"] == [
        {"appointment_id": early.id, "start_time": "09:00", "end_time": "09:30",
         "patient_name": "Early Bird", "status": "completed"},
        {"appointment_id": late.id, "start_time": "16:00", "end_time": "16:30",
         "patient_name": "Late Riser", "status": "scheduled"},
    ]


def test_doctor_cannot_pick_another_date(client, make_doctor, make_patient, auth_header, slot):
    """Query parameters are ignored: the view is always the clinic's today."""
    doc_user, doctor = make_doctor()
    seed_appt(doctor, make_patient(), slot(doctor, day=TODAY + timedelta(days=1)))
    for params in ({"date": "2030-06-16"}, {"from": "2030-06-01", "to": "2030-06-30"}):
        data = client.get("/doctor/schedule/today", query_string=params,
                          headers=auth_header(doc_user)).get_json()["data"]
        assert data["date"] == "2030-06-15" and data["appointments"] == []


def test_doctor_schedule_by_date_with_day_counts(client, make_doctor, make_patient, auth_header, slot):
    doc_user, doctor = make_doctor()
    _, other = make_doctor()
    p = make_patient(name="Future Pat")
    d3 = TODAY + timedelta(days=3)
    a1 = seed_appt(doctor, p, slot(doctor, day=d3, start=time(11)))
    a0 = seed_appt(doctor, p, slot(doctor, day=d3, start=time(9)))
    seed_appt(doctor, p, slot(doctor, day=d3, start=time(14)), status="cancelled", cancelled_by="patient")
    seed_appt(doctor, p, slot(doctor, day=TODAY, start=time(16)))
    seed_appt(doctor, p, slot(doctor, day=TODAY + timedelta(days=31)))      # beyond horizon
    seed_appt(other, p, slot(other, day=d3, start=time(10)))                # other doctor
    h = auth_header(doc_user)

    data = client.get("/doctor/schedule", query_string={"date": d3.isoformat()}, headers=h).get_json()["data"]
    assert data["date"] == d3.isoformat() and data["today"] == "2030-06-15"
    assert [a["appointment_id"] for a in data["appointments"]] == [a0.id, a1.id]
    assert len(data["days"]) == 31 and data["days"][0]["date"] == "2030-06-15"
    counts = {d["date"]: d["count"] for d in data["days"] if d["count"]}
    assert counts == {"2030-06-15": 1, d3.isoformat(): 2}

    # default = today
    data = client.get("/doctor/schedule", headers=h).get_json()["data"]
    assert data["date"] == "2030-06-15" and len(data["appointments"]) == 1


def test_doctor_schedule_rejects_dates_outside_window(client, make_doctor, auth_header):
    doc_user, _ = make_doctor()
    h = auth_header(doc_user)
    for bad in ("2030-06-14", "2030-07-16", "not-a-date"):
        assert client.get("/doctor/schedule", query_string={"date": bad}, headers=h).status_code == 400
    assert client.get("/doctor/schedule", query_string={"date": "2030-07-15"}, headers=h).status_code == 200


def test_doctor_today_uses_clinic_calendar_day_not_utc(client, monkeypatch, make_doctor, make_patient,
                                                       auth_header, slot):
    """20:00 UTC on the 14th is already 01:30 on the 15th in Asia/Kolkata."""
    monkeypatch.setattr(timeutils, "utcnow", lambda: datetime(2030, 6, 14, 20, 0, tzinfo=timezone.utc))
    doc_user, doctor = make_doctor()
    p = make_patient()
    on_15th = seed_appt(doctor, p, slot(doctor, day=date(2030, 6, 15), start=time(9)))
    seed_appt(doctor, p, slot(doctor, day=date(2030, 6, 14), start=time(21)))   # the UTC date
    data = client.get("/doctor/schedule/today", headers=auth_header(doc_user)).get_json()["data"]
    assert data["date"] == "2030-06-15"
    assert [a["appointment_id"] for a in data["appointments"]] == [on_15th.id]


def test_doctor_has_no_write_access(client, make_doctor, make_patient, auth_header, slot):
    doc_user, doctor = make_doctor()
    appt = seed_appt(doctor, make_patient(), slot(doctor))
    h = auth_header(doc_user)
    attempts = [
        ("POST", f"/appointments/{appt.id}/cancel"),
        ("POST", f"/manager/appointments/{appt.id}/cancel"),
        ("POST", f"/manager/doctors/{doctor.id}/slots/bulk"),
        ("PATCH", f"/manager/slots/{appt.slot_id}"),
        ("PATCH", f"/manager/doctors/{doctor.id}/status"),
        ("PATCH", f"/manager/doctors/{doctor.id}"),
        ("GET", "/manager/appointments"),
    ]
    for method, url in attempts:
        assert client.open(url, method=method, json={"is_active": False, "status": "blocked"},
                           headers=h).status_code == 403, url
    db.session.expire_all()
    assert db.session.get(Appointment, appt.id).status == "scheduled"


# ======================= patient cancel window =======================

def test_patient_list_and_cancel_window(client, make_doctor, make_patient, auth_header, slot):
    _, doctor = make_doctor()
    p = make_patient()
    h = auth_header(p)
    upcoming = seed_appt(doctor, p, slot(doctor))
    past = seed_appt(doctor, p, slot(doctor, day=TODAY - timedelta(days=3)))
    rows = {a["appointment_id"]: a for a in client.get("/appointments/my", headers=h).get_json()["data"]}
    assert (rows[upcoming.id]["status"], rows[upcoming.id]["can_cancel"]) == ("scheduled", True)
    assert (rows[past.id]["status"], rows[past.id]["can_cancel"]) == ("completed", False)
    assert client.post(f"/appointments/{past.id}/cancel", headers=h).status_code == 409
    assert client.post(f"/appointments/{upcoming.id}/cancel", headers=h).status_code == 200


# ======================= CLI =======================

def test_cli_create_manager(app):
    runner = app.test_cli_runner()
    res = runner.invoke(args=["create-manager", "--name", "Front Desk", "--email", "desk@example.com",
                              "--password", "secret12"])
    assert res.exit_code == 0, res.output
    assert User.query.filter_by(email="desk@example.com").one().role == "manager"
    again = runner.invoke(args=["create-manager", "--name", "Front Desk", "--email", "desk@example.com",
                                "--password", "secret12"])
    assert again.exit_code != 0 and "already exists" in again.output
    bad = runner.invoke(args=["create-manager", "--name", "X", "--email", "x", "--password", "1"])
    assert bad.exit_code != 0


def test_manager_from_cli_can_login_only_on_manager_portal(app, client):
    app.test_cli_runner().invoke(args=["create-manager", "--name", "Front Desk", "--email", "desk@example.com",
                                       "--password", "secret12"])
    login = lambda portal: client.post("/auth/login", json={"email": "desk@example.com",
                                                            "password": "secret12", "portal": portal})
    assert login("manager").status_code == 200
    assert login("patient").status_code == 403
    assert login("doctor").status_code == 403


def test_cli_complete_appointments(app, make_doctor, make_patient, slot):
    _, doctor = make_doctor()
    p = make_patient()
    ended = seed_appt(doctor, p, slot(doctor, day=TODAY, start=time(11)))        # 11:00-11:30, over
    running = seed_appt(doctor, p, slot(doctor, day=TODAY, start=time(11, 45)))  # until 12:15
    future = seed_appt(doctor, p, slot(doctor))
    cancelled = seed_appt(doctor, p, slot(doctor, day=TODAY - timedelta(days=1)), status="cancelled",
                          cancelled_by="patient")
    res = app.test_cli_runner().invoke(args=["complete-appointments"])
    assert res.exit_code == 0 and "Marked 1" in res.output
    db.session.expire_all()
    assert [db.session.get(Appointment, a.id).status for a in (ended, running, future, cancelled)] == [
        "completed", "scheduled", "scheduled", "cancelled"]
