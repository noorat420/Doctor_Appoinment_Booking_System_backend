"""WhatsApp notifications (replaces Resend email)

- users.phone VARCHAR(20) NULL            (patient's WhatsApp/mobile number, E.164)
- appointments.whatsapp_kind/status/sid/error NULL (+ index on whatsapp_sid for the
  Twilio status webhook)

All columns are nullable additions: no backfill, safe on a live table.

Revision ID: 2a5_whatsapp
Revises: 2a4_timestamps_tz
Create Date: 2026-12-02
"""
from alembic import op
import sqlalchemy as sa


revision = "2a5_whatsapp"
down_revision = "2a4_timestamps_tz"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("users") as b:
        b.add_column(sa.Column("phone", sa.String(length=20), nullable=True))

    with op.batch_alter_table("appointments") as b:
        b.add_column(sa.Column("whatsapp_kind", sa.String(length=16), nullable=True))
        b.add_column(sa.Column("whatsapp_status", sa.String(length=16), nullable=True))
        b.add_column(sa.Column("whatsapp_sid", sa.String(length=64), nullable=True))
        b.add_column(sa.Column("whatsapp_error", sa.String(length=16), nullable=True))
        b.create_index("ix_appointments_whatsapp_sid", ["whatsapp_sid"])


def downgrade():
    with op.batch_alter_table("appointments") as b:
        b.drop_index("ix_appointments_whatsapp_sid")
        b.drop_column("whatsapp_error")
        b.drop_column("whatsapp_sid")
        b.drop_column("whatsapp_status")
        b.drop_column("whatsapp_kind")

    with op.batch_alter_table("users") as b:
        b.drop_column("phone")
