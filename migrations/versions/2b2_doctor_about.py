"""Doctor qualifications + about text

- doctors.qualifications VARCHAR(255) NULL
- doctors.about TEXT NULL

Revision ID: 2b2_doctor_about
Revises: 2b1_manager_role
Create Date: 2026-12-03
"""
from alembic import op
import sqlalchemy as sa


revision = "2b2_doctor_about"
down_revision = "2b1_manager_role"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("doctors") as b:
        b.add_column(sa.Column("qualifications", sa.String(length=255), nullable=True))
        b.add_column(sa.Column("about", sa.Text(), nullable=True))


def downgrade():
    with op.batch_alter_table("doctors") as b:
        b.drop_column("about")
        b.drop_column("qualifications")
