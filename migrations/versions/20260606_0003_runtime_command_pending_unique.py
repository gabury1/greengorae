"""add pending command ack uniqueness

Revision ID: 20260606_0003
Revises: 20260606_0002
Create Date: 2026-06-06

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20260606_0003"
down_revision: Union[str, None] = "20260606_0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_index(
        "uq_runtime_command_logs_pending_ack_key",
        "command_logs",
        ["hub_id", "cmd_id"],
        unique=True,
        schema="runtime",
        postgresql_where=sa.text("status = 'pending'"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_runtime_command_logs_pending_ack_key",
        table_name="command_logs",
        schema="runtime",
    )
