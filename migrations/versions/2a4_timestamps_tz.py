"""2.x audit timestamps -> TIMESTAMPTZ

users.created_at and appointments.created_at were naive UTC (TIMESTAMP); convert to
TIMESTAMPTZ interpreting the stored values as UTC. Postgres only: SQLite has no
timezone-aware column type, so this is a no-op there.

Revision ID: 2a4_timestamps_tz
Revises: 2a3_doctor_is_active
Create Date: 2026-11-20
"""
from alembic import op
import sqlalchemy as sa


revision = "2a4_timestamps_tz"
down_revision = "2a3_doctor_is_active"
branch_labels = None
depends_on = None

TABLES = ("users", "appointments")


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    for table in TABLES:
        op.alter_column(table, "created_at",
                        type_=sa.DateTime(timezone=True),
                        existing_type=sa.DateTime(),
                        existing_nullable=True,
                        postgresql_using="created_at AT TIME ZONE 'UTC'")


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    for table in TABLES:
        op.alter_column(table, "created_at",
                        type_=sa.DateTime(),
                        existing_type=sa.DateTime(timezone=True),
                        existing_nullable=True,
                        postgresql_using="created_at AT TIME ZONE 'UTC'")
