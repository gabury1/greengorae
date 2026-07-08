"""ensure one open store invitation per store role

Revision ID: 20260708_0001
Revises: 20260706_0001
Create Date: 2026-07-08

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20260708_0001"
down_revision: Union[str, None] = "20260706_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_INDEX_NAME = "uq_store_invitations_open_per_store_role"


def upgrade() -> None:
    op.execute(
        """
        with ranked as (
            select
                id,
                row_number() over (
                    partition by store_id, invite_role
                    order by created_at desc, id desc
                ) as rn
            from store_invitations
            where used_at is null
              and revoked_at is null
        )
        update store_invitations si
        set revoked_at = now()
        from ranked r
        where si.id = r.id
          and r.rn > 1
        """
    )
    op.create_index(
        _INDEX_NAME,
        "store_invitations",
        ["store_id", "invite_role"],
        unique=True,
        postgresql_where=sa.text("used_at is null and revoked_at is null"),
    )


def downgrade() -> None:
    op.drop_index(_INDEX_NAME, table_name="store_invitations")
