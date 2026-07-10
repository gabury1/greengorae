"""create rule_control_state table (규칙 기반 자동제어 매장별 상태)

Revision ID: 20260711_0001
Revises: 20260710_0001
Create Date: 2026-07-11

매장당 1행(store_id PK) upsert. controller_state_snapshots(W행렬, append-only)와 별개의
경량 상태 — phase 머신 존별 모드/시각 + 주방 FSM.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "20260711_0001"
down_revision: Union[str, None] = "20260710_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def uuid_col() -> sa.Uuid:
    return sa.Uuid()


def ts_col() -> sa.DateTime:
    return sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "rule_control_state",
        sa.Column("store_id", uuid_col(), nullable=False),
        sa.Column("state", postgresql.JSONB(), nullable=False),
        sa.Column(
            "updated_at",
            ts_col(),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("store_id", name="pk_rule_control_state"),
        sa.ForeignKeyConstraint(
            ["store_id"], ["stores.id"],
            name="fk_rule_control_state_store_id_stores", ondelete="CASCADE",
        ),
    )


def downgrade() -> None:
    op.drop_table("rule_control_state")
