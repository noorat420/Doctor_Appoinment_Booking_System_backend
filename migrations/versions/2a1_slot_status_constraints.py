"""2.1 slot status + constraints

- availability_slots.status ('available'|'booked'|'blocked'), backfilled from is_booked
  and from active appointments
- availability_slots.created_at
- UNIQUE (doctor_id, date, start_time), CHECK (end_time > start_time), CHECK status,
  INDEX (doctor_id, date)
- is_booked is kept (written alongside status) until task 10.3.

Fails with a clear message, changing nothing, if existing rows would violate the new
constraints. Fix those rows by hand, then re-run.

Revision ID: 2a1_slot_status
Revises: 1e00cca91a97
Create Date: 2026-11-20
"""
from alembic import op
import sqlalchemy as sa


revision = "2a1_slot_status"
down_revision = "1e00cca91a97"
branch_labels = None
depends_on = None


def _batch(table: str):
    # SQLite can't ALTER constraints in place -> rebuild the table. Postgres alters in place.
    recreate = "always" if op.get_bind().dialect.name == "sqlite" else "auto"
    return op.batch_alter_table(table, recreate=recreate)


def _preflight(bind) -> None:
    dupes = bind.execute(sa.text(
        "SELECT doctor_id, date, start_time, COUNT(*) AS n FROM availability_slots "
        "GROUP BY doctor_id, date, start_time HAVING COUNT(*) > 1 "
        "ORDER BY doctor_id, date, start_time"
    )).fetchall()
    bad_times = bind.execute(sa.text(
        "SELECT id FROM availability_slots WHERE end_time <= start_time ORDER BY id"
    )).fetchall()

    problems = []
    if dupes:
        rows = "; ".join(f"doctor {r[0]} {r[1]} {r[2]} x{r[3]}" for r in dupes[:20])
        problems.append(f"{len(dupes)} duplicate (doctor_id, date, start_time) groups: {rows}")
    if bad_times:
        problems.append("slots with end_time <= start_time, ids: "
                        + ", ".join(str(r[0]) for r in bad_times[:50]))
    if problems:
        raise RuntimeError(
            "Migration 2a1_slot_status aborted, existing data violates new constraints -> "
            + " | ".join(problems)
        )


def upgrade():
    bind = op.get_bind()
    _preflight(bind)

    with _batch("availability_slots") as b:
        b.add_column(sa.Column("status", sa.String(length=16), nullable=False,
                               server_default="available"))
        b.add_column(sa.Column("created_at", sa.DateTime(timezone=True), nullable=True,
                               server_default=sa.func.current_timestamp()))

    op.execute(
        "UPDATE availability_slots SET status = 'booked' "
        "WHERE is_booked = true "
        "OR id IN (SELECT slot_id FROM appointments WHERE status = 'booked')"
    )
    # Keep the legacy flag consistent with the backfilled status.
    op.execute("UPDATE availability_slots SET is_booked = (status = 'booked')")

    with _batch("availability_slots") as b:
        b.create_unique_constraint("uq_slot_doctor_date_start", ["doctor_id", "date", "start_time"])
        b.create_check_constraint("ck_slot_end_after_start", "end_time > start_time")
        b.create_check_constraint("ck_slot_status", "status IN ('available', 'booked', 'blocked')")

    op.create_index("ix_slot_doctor_date", "availability_slots", ["doctor_id", "date"])


def downgrade():
    op.drop_index("ix_slot_doctor_date", table_name="availability_slots")

    with _batch("availability_slots") as b:
        b.drop_constraint("ck_slot_status", type_="check")
        b.drop_constraint("ck_slot_end_after_start", type_="check")
        b.drop_constraint("uq_slot_doctor_date_start", type_="unique")

    op.execute("UPDATE availability_slots SET is_booked = (status = 'booked')")

    with _batch("availability_slots") as b:
        b.drop_column("created_at")
        b.drop_column("status")
