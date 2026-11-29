"""add scroll_clicks to activity_samples

Revision ID: 003
Revises: 002
Create Date: 2026-11-26
"""
from alembic import op
import sqlalchemy as sa

revision = "003"
down_revision = "002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "activity_samples",
        sa.Column("scroll_clicks", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_column("activity_samples", "scroll_clicks")
