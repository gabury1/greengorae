"""add rule_control_state table (규칙 기반 자동제어 v1 상태)

1매장 1행 upsert. 스펙: docs/superpowers/specs/2026-07-11-rule-based-auto-control-design.md §9.
기존 controller_state_snapshots(W행렬)는 건드리지 않는다.

Revision ID: 20260711_0001
Revises: 20260710_0001
Create Date: 2026-07-11

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20260711_0001"
down_revision: Union[str, None] = "20260710_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "rule_control_state",
        sa.Column("store_id", postgresql.UUID(as_uuid=False), nullable=False),
        sa.Column("schema_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("state", postgresql.JSONB(), nullable=False),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(
            ["store_id"], ["stores.id"], name="fk_rule_control_state_store_id_stores"
        ),
        sa.PrimaryKeyConstraint("store_id", name="pk_rule_control_state"),
    )


def downgrade() -> None:
    op.drop_table("rule_control_state")
