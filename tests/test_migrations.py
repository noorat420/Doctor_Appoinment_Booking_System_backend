"""Phase 2 migrations: upgrade/downgrade with legacy data, preflight abort, model/schema drift.

Runs on a temp SQLite file always, and on Postgres too when TEST_DATABASE_URL is set
(e.g. a local Docker container). The Postgres database is WIPED (public schema dropped) —
never point it at a real database.
"""
import os
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from flask_migrate import downgrade, upgrade

from extensions import db
from factory import create_app

MIGRATIONS = str(Path(__file__).resolve().parent.parent / "migrations")
BASE_REV = "1e00cca91a97"
HEAD_REV = "2b3_password_reset"

BACKENDS = ["sqlite"]
if (os.getenv("TEST_DATABASE_URL") or "").startswith("postgresql"):
    BACKENDS.append("postgres")


@pytest.fixture(params=BACKENDS)
def mig_app(request, tmp_path):
    if request.param == "sqlite":
        url = f"sqlite:///{(tmp_path / 'mig.db').as_posix()}"
    else:
        url = os.environ["TEST_DATABASE_URL"]
    app = create_app({
        "TESTING": True,
        "SQLALCHEMY_DATABASE_URI": url,
        "SQLALCHEMY_ENGINE_OPTIONS": {},
        "JWT_SECRET_KEY": "test-jwt-secret-key-that-is-at-least-32-bytes",
    })
    with app.app_context():
        if request.param == "postgres":
            with db.engine.begin() as conn:
                conn.execute(sa.text("DROP SCHEMA public CASCADE; CREATE SCHEMA public"))
        yield app
        db.session.remove()
        db.engine.dispose()


def _exec(sql: str, **params):
    with db.engine.begin() as conn:
        return conn.execute(sa.text(sql), params)


def _rows(sql: str, **params):
    with db.engine.connect() as conn:
        return conn.execute(sa.text(sql), params).fetchall()


def _seed_legacy():
    """Data shaped like production before Phase 2."""
    _exec("INSERT INTO users (id, name, email, password_hash, role, created_at) VALUES "
          "(1, 'Doc', 'd@x.com', 'h', 'doctor', '2026-01-01 10:00:00'), "
          "(2, 'Pat', 'p@x.com', 'h', 'patient', '2026-01-01 10:00:00')")
    _exec("INSERT INTO doctors (id, user_id, designation, specialization) VALUES (1, 1, 'Dr.', 'GP')")
    _exec("INSERT INTO availability_slots (id, doctor_id, date, start_time, end_time, is_booked) VALUES "
          "(1, 1, '2030-01-01', '09:00:00', '09:30:00', :f), "   # free
          "(2, 1, '2030-01-01', '09:30:00', '10:00:00', :t), "   # booked via flag
          "(3, 1, '2030-01-01', '10:00:00', '10:30:00', :f), "   # booked appointment, stale flag
          "(4, 1, '2030-01-01', '10:30:00', '11:00:00', :f)",    # cancelled appointment only
          t=True, f=False)
    _exec("INSERT INTO appointments (id, doctor_id, patient_id, slot_id, status, created_at) VALUES "
          "(1, 1, 2, 2, 'booked', '2026-01-02 10:00:00'), "
          "(2, 1, 2, 3, 'booked', '2026-01-02 10:00:00'), "
          "(3, 1, 2, 4, 'cancelled', '2026-01-02 10:00:00')")


def _insert_appt(appt_id: int, slot_id: int, status: str):
    _exec("INSERT INTO appointments (id, doctor_id, patient_id, slot_id, status) "
          "VALUES (:i, 1, 2, :s, :st)", i=appt_id, s=slot_id, st=status)


def test_upgrade_backfills_and_downgrade_restores(mig_app):
    upgrade(MIGRATIONS, BASE_REV)
    _seed_legacy()
    upgrade(MIGRATIONS, "head")

    statuses = dict(_rows("SELECT id, status FROM availability_slots ORDER BY id"))
    assert statuses == {1: "available", 2: "booked", 3: "booked", 4: "available"}
    flags = {r[0]: bool(r[1]) for r in _rows("SELECT id, is_booked FROM availability_slots")}
    assert flags == {1: False, 2: True, 3: True, 4: False}
    assert _rows("SELECT is_active FROM doctors")[0][0] in (True, 1)

    # 2.1 constraints
    with pytest.raises(sa.exc.IntegrityError):
        _exec("INSERT INTO availability_slots (doctor_id, date, start_time, end_time) "
              "VALUES (1, '2030-01-01', '09:00:00', '09:45:00')")
    with pytest.raises(sa.exc.IntegrityError):
        _exec("INSERT INTO availability_slots (doctor_id, date, start_time, end_time) "
              "VALUES (1, '2030-01-02', '10:00:00', '09:00:00')")
    with pytest.raises(sa.exc.IntegrityError):
        _exec("UPDATE availability_slots SET status = 'nope' WHERE id = 1")

    # 2b1: legacy 'booked' -> 'scheduled'; new CHECKs on status / role
    assert dict(_rows("SELECT id, status FROM appointments ORDER BY id")) == {
        1: "scheduled", 2: "scheduled", 3: "cancelled"}
    with pytest.raises(sa.exc.IntegrityError):
        _insert_appt(20, 1, "booked")
    with pytest.raises(sa.exc.IntegrityError):
        _exec("INSERT INTO users (name, email, password_hash, role) VALUES ('X', 'x@x.com', 'h', 'admin')")
    _exec("INSERT INTO users (name, email, password_hash, role) VALUES ('M', 'm@x.com', 'h', 'manager')")

    # partial index: history allowed, only one active (scheduled) booking per slot
    _insert_appt(10, 4, "scheduled")           # slot 4 already has a cancelled row
    _insert_appt(11, 4, "cancelled")
    _insert_appt(15, 4, "completed")
    with pytest.raises(sa.exc.IntegrityError):
        _insert_appt(12, 4, "scheduled")
    _exec("DELETE FROM appointments WHERE id = 15")

    downgrade(MIGRATIONS, "2a5_whatsapp")
    assert dict(_rows("SELECT id, status FROM appointments WHERE id IN (1, 3, 10)")) == {
        1: "booked", 3: "cancelled", 10: "booked"}

    downgrade(MIGRATIONS, BASE_REV)
    flags = {r[0]: bool(r[1]) for r in _rows("SELECT id, is_booked FROM availability_slots")}
    assert flags == {1: False, 2: True, 3: True, 4: False}
    # lossy downgrade kept exactly one row per slot, preferring the booked one
    assert _rows("SELECT id FROM appointments WHERE slot_id = 4") == [(10,)]
    _insert_appt(13, 1, "booked")
    with pytest.raises(sa.exc.IntegrityError):  # UNIQUE (slot_id) is back
        _insert_appt(14, 1, "cancelled")

    upgrade(MIGRATIONS, "head")  # re-upgrade works after a downgrade


def test_upgrade_aborts_on_duplicate_slots(mig_app):
    upgrade(MIGRATIONS, BASE_REV)
    _seed_legacy()
    _exec("INSERT INTO availability_slots (id, doctor_id, date, start_time, end_time, is_booked) "
          "VALUES (99, 1, '2030-01-01', '09:00:00', '09:30:00', :f)", f=False)

    # Flask-Migrate logs the RuntimeError ("... duplicate (doctor_id, date, start_time) ...")
    # and exits non-zero.
    with pytest.raises(SystemExit):
        upgrade(MIGRATIONS, "head")

    # nothing applied (Postgres DDL is transactional; SQLite preflight runs before any change)
    with db.engine.connect() as conn:
        assert MigrationContext.configure(conn).get_current_revision() == BASE_REV


def test_models_match_migrated_schema(mig_app):
    upgrade(MIGRATIONS, "head")
    with db.engine.connect() as conn:
        ctx = MigrationContext.configure(conn, opts={"compare_type": True})
        diff = compare_metadata(ctx, db.metadata)
    assert diff == [], f"models and migrations disagree: {diff}"
