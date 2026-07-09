"""allow multiple active owners per store

Revision ID: 20260709_0002
Revises: 20260709_0001
Create Date: 2026-07-09

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20260709_0002"
down_revision: Union[str, None] = "20260709_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_INDEX_NAME = "uq_memberships_active_owner_per_store"


def upgrade() -> None:
    op.drop_index(_INDEX_NAME, table_name="memberships")


def downgrade() -> None:
    op.execute(
        """
        with ranked as (
            select
                id,
                row_number() over (
                    partition by store_id
                    order by created_at asc, id asc
                ) as rn
            from memberships
            where store_role = 'owner'
              and status = 'active'
        )
        update memberships m
        set store_role = 'manager',
            updated_at = now()
        from ranked r
        where m.id = r.id
          and r.rn > 1
        """
    )
    op.create_index(
        _INDEX_NAME,
        "memberships",
        ["store_id"],
        unique=True,
        postgresql_where=sa.text("store_role = 'owner' and status = 'active'"),
    )
