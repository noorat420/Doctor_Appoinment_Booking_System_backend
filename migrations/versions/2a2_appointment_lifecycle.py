"""2.2 appointment lifecycle

- drop UNIQUE (slot_id) -> partial unique index uq_appt_active_slot (slot_id) WHERE status = 'booked'
  so cancelled appointments stay as history and a slot can be re-booked
- appointments.cancelled_at, appointments.cancelled_by
- indexes on patient_id, doctor_id

Downgrade is LOSSY: to restore UNIQUE (slot_id) it keeps one row per slot (the booked one,
else the newest) and deletes the other cancelled history rows.

Revision ID: 2a2_appt_lifecycle
Revises: 2a1_slot_status
Create Date: 2026-11-20
"""
from alembic import op
import sqlalchemy as sa


revision = "2a2_appt_lifecycle"
down_revision = "2a1_slot_status"
branch_labels = None
depends_on = None

ACTIVE = sa.text("status = 'booked'")
# Name Postgres gives an unnamed UNIQUE (slot_id) on appointments; reused on downgrade.
PG_DEFAULT_UQ_NAME = "appointments_slot_id_key"


def _is_sqlite() -> bool:
    return op.get_bind().dialect.name == "sqlite"


def _batch(table: str, **kw):
    return op.batch_alter_table(table, recreate="always" if _is_sqlite() else "auto", **kw)


def _drop_slot_unique() -> None:
    inspector = sa.inspect(op.get_bind())
    match = [uc for uc in inspector.get_unique_constraints("appointments")
             if uc["column_names"] == ["slot_id"]]
    if not match:
        raise RuntimeError("Expected a UNIQUE (slot_id) constraint on appointments; none found")
    name = match[0]["name"]

    if _is_sqlite():
        # SQLite reflects the original inline constraint without a name; the convention
        # gives it one so batch mode can drop it.
        convention = {"uq": "uq_%(table_name)s_%(column_0_name)s"}
        with _batch("appointments", naming_convention=convention) as b:
            b.drop_constraint(name or "uq_appointments_slot_id", type_="unique")
        return

    op.drop_constraint(name, "appointments", type_="unique")


def upgrade():
    _drop_slot_unique()

    with _batch("appointments") as b:
        b.add_column(sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True))
        b.add_column(sa.Column("cancelled_by", sa.String(length=16), nullable=True))

    op.create_index("uq_appt_active_slot", "appointments", ["slot_id"], unique=True,
                    postgresql_where=ACTIVE, sqlite_where=ACTIVE)
    op.create_index("ix_appointments_patient_id", "appointments", ["patient_id"])
    op.create_index("ix_appointments_doctor_id", "appointments", ["doctor_id"])


def downgrade():
    op.drop_index("ix_appointments_doctor_id", table_name="appointments")
    op.drop_index("ix_appointments_patient_id", table_name="appointments")
    op.drop_index("uq_appt_active_slot", table_name="appointments")

    op.execute(
        "DELETE FROM appointments WHERE id NOT IN ("
        " SELECT COALESCE(MAX(CASE WHEN status = 'booked' THEN id END), MAX(id))"
        " FROM appointments GROUP BY slot_id)"
    )

    with _batch("appointments") as b:
        b.drop_column("cancelled_by")
        b.drop_column("cancelled_at")
        b.create_unique_constraint(PG_DEFAULT_UQ_NAME, ["slot_id"])
