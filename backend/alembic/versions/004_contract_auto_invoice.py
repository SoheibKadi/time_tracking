"""add auto_invoice to contracts

Revision ID: 004
Revises: 003
Create Date: 2026-11-29
"""
from alembic import op
import sqlalchemy as sa

revision = "004"
down_revision = "003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "contracts",
        sa.Column("auto_invoice", sa.Boolean(), nullable=False, server_default="false"),
    )


def downgrade() -> None:
    op.drop_column("contracts", "auto_invoice")
