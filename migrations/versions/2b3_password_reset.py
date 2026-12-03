"""Forgot-password via WhatsApp code

- users.reset_code_hash VARCHAR(64) NULL
- users.reset_expires_at TIMESTAMPTZ NULL
- users.reset_sent_at TIMESTAMPTZ NULL
- users.reset_attempts INTEGER NOT NULL DEFAULT 0

Revision ID: 2b3_password_reset
Revises: 2b2_doctor_about
Create Date: 2026-12-03
"""
from alembic import op
import sqlalchemy as sa


revision = "2b3_password_reset"
down_revision = "2b2_doctor_about"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("users") as b:
        b.add_column(sa.Column("reset_code_hash", sa.String(length=64), nullable=True))
        b.add_column(sa.Column("reset_expires_at", sa.DateTime(timezone=True), nullable=True))
        b.add_column(sa.Column("reset_sent_at", sa.DateTime(timezone=True), nullable=True))
        b.add_column(sa.Column("reset_attempts", sa.Integer(), nullable=False, server_default="0"))


def downgrade():
    with op.batch_alter_table("users") as b:
        b.drop_column("reset_attempts")
        b.drop_column("reset_sent_at")
        b.drop_column("reset_expires_at")
        b.drop_column("reset_code_hash")
