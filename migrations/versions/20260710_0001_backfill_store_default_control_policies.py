"""backfill default store-level control policies

Revision ID: 20260710_0001
Revises: 20260709_0002
Create Date: 2026-07-10

"""
from typing import Sequence, Union

from alembic import op


revision: str = "20260710_0001"
down_revision: Union[str, None] = "20260709_0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_BACKFILL_SOURCE = "dashboard_store_default_policy_backfill_20260710"


def upgrade() -> None:
    op.execute(
        f"""
        insert into control_policies (
            id,
            store_id,
            aircon_id,
            name,
            mode,
            status,
            min_target_temp,
            max_target_temp,
            default_target_temp,
            temperature_deadband_c,
            min_command_interval_seconds,
            business_hours_only,
            parameters
        )
        select
            gen_random_uuid(),
            s.id,
            null,
            'Dashboard Default Policy',
            'AUTO_CONTROL',
            'ACTIVE',
            24.00,
            26.00,
            25.00,
            0.50,
            300,
            true,
            jsonb_build_object('source', '{_BACKFILL_SOURCE}')
        from stores s
        where not exists (
            select 1
            from control_policies cp
            where cp.store_id = s.id
              and cp.aircon_id is null
              and cp.status = 'ACTIVE'
        )
        on conflict (store_id) where aircon_id is null and status = 'ACTIVE'
        do nothing
        """
    )


def downgrade() -> None:
    op.execute(
        f"""
        delete from control_policies
        where aircon_id is null
          and status = 'ACTIVE'
          and parameters ->> 'source' = '{_BACKFILL_SOURCE}'
        """
    )
