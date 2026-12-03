"""Manager role + appointment lifecycle (scheduled / cancelled / completed)

- users.role: CHECK IN ('patient', 'doctor', 'manager')
- appointments.status: 'booked' -> 'scheduled' (NULL -> 'scheduled'), NOT NULL DEFAULT
  'scheduled', CHECK IN ('scheduled', 'cancelled', 'completed')
- uq_appt_active_slot rebuilt as WHERE status = 'scheduled'
- appointments.cancelled_by: CHECK IN ('patient', 'manager', 'doctor') ('doctor' = history)
- appointments.booked_by VARCHAR(16) NULL ('patient' | 'manager'; NULL = legacy rows)

Preflight aborts, changing nothing, if a user has an unknown role or an appointment has an
unknown status / cancelled_by. Fix those rows by hand and re-run.

Downgrade: scheduled/completed -> 'booked'. Manager users are kept (the old code can't
sign them in); delete them by hand if needed.

Revision ID: 2b1_manager_role
Revises: 2a5_whatsapp
Create Date: 2026-12-02
"""
from alembic import op
import sqlalchemy as sa


revision = "2b1_manager_role"
down_revision = "2a5_whatsapp"
branch_labels = None
depends_on = None


def _is_sqlite() -> bool:
    return op.get_bind().dialect.name == "sqlite"


def _batch(table: str):
    return op.batch_alter_table(table, recreate="always" if _is_sqlite() else "auto")


def _preflight(bind) -> None:
    problems = []
    bad_roles = bind.execute(sa.text(
        "SELECT id, role FROM users WHERE role NOT IN ('patient', 'doctor', 'manager') ORDER BY id"
    )).fetchall()
    if bad_roles:
        problems.append("users with unknown role: " + ", ".join(f"{r[0]}={r[1]!r}" for r in bad_roles[:50]))
    bad_status = bind.execute(sa.text(
        "SELECT id, status FROM appointments "
        "WHERE status IS NOT NULL AND status NOT IN ('booked', 'scheduled', 'cancelled', 'completed') "
        "ORDER BY id"
    )).fetchall()
    if bad_status:
        problems.append("appointments with unknown status: "
                        + ", ".join(f"{r[0]}={r[1]!r}" for r in bad_status[:50]))
    bad_by = bind.execute(sa.text(
        "SELECT id, cancelled_by FROM appointments "
        "WHERE cancelled_by IS NOT NULL AND cancelled_by NOT IN ('patient', 'doctor', 'manager') "
        "ORDER BY id"
    )).fetchall()
    if bad_by:
        problems.append("appointments with unknown cancelled_by: "
                        + ", ".join(f"{r[0]}={r[1]!r}" for r in bad_by[:50]))
    if problems:
        raise RuntimeError("Migration 2b1_manager_role aborted -> " + " | ".join(problems))


def upgrade():
    _preflight(op.get_bind())

    # Drop the partial index first: SQLite batch rebuilds can't carry a WHERE clause over.
    op.drop_index("uq_appt_active_slot", table_name="appointments")
    op.execute("UPDATE appointments SET status = 'scheduled' WHERE status = 'booked' OR status IS NULL")

    with _batch("appointments") as b:
        b.add_column(sa.Column("booked_by", sa.String(length=16), nullable=True))
        b.alter_column("status", existing_type=sa.String(length=20), nullable=False,
                       server_default="scheduled")
        b.create_check_constraint("ck_appt_status", "status IN ('scheduled', 'cancelled', 'completed')")
        b.create_check_constraint("ck_appt_cancelled_by",
                                  "cancelled_by IS NULL OR cancelled_by IN ('patient', 'manager', 'doctor')")
        b.create_check_constraint("ck_appt_booked_by",
                                  "booked_by IS NULL OR booked_by IN ('patient', 'manager')")

    active = sa.text("status = 'scheduled'")
    op.create_index("uq_appt_active_slot", "appointments", ["slot_id"], unique=True,
                    postgresql_where=active, sqlite_where=active)

    with _batch("users") as b:
        b.create_check_constraint("ck_user_role", "role IN ('patient', 'doctor', 'manager')")


def downgrade():
    with _batch("users") as b:
        b.drop_constraint("ck_user_role", type_="check")

    op.drop_index("uq_appt_active_slot", table_name="appointments")

    with _batch("appointments") as b:
        b.drop_constraint("ck_appt_booked_by", type_="check")
        b.drop_constraint("ck_appt_cancelled_by", type_="check")
        b.drop_constraint("ck_appt_status", type_="check")
        b.alter_column("status", existing_type=sa.String(length=20), nullable=True, server_default=None)
        b.drop_column("booked_by")

    op.execute("UPDATE appointments SET status = 'booked' WHERE status IN ('scheduled', 'completed')")

    booked = sa.text("status = 'booked'")
    op.create_index("uq_appt_active_slot", "appointments", ["slot_id"], unique=True,
                    postgresql_where=booked, sqlite_where=booked)
