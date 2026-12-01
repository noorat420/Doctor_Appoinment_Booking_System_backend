"""2.3 doctor soft-deactivate

- doctors.is_active BOOLEAN NOT NULL DEFAULT true (all existing doctors stay active)

Revision ID: 2a3_doctor_is_active
Revises: 2a2_appt_lifecycle
Create Date: 2026-11-20
"""
from alembic import op
import sqlalchemy as sa


revision = "2a3_doctor_is_active"
down_revision = "2a2_appt_lifecycle"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("doctors") as b:
        b.add_column(sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()))


def downgrade():
    with op.batch_alter_table("doctors") as b:
        b.drop_column("is_active")
