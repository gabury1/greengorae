"""device_commands 에 이번 틱 명령 조회용 부분 인덱스를 건다

Revision ID: 20261205_0001
Revises: 20261201_0001
Create Date: 2026-12-05

스케줄러가 명령을 기록하기 전에 이번 틱 명령이 이미 있는지 찾는다(`find_scheduled_since`,
`aircon_id IN (…) AND tick_at >= :tick_at`). 인덱스가 `(aircon_id, created_at)` 뿐이면 그 에어컨들의
명령 이력 전체를 읽은 뒤 `tick_at` 으로 거른다.

    ix_device_commands_aircon_tick_at   (aircon_id, tick_at) WHERE tick_at IS NOT NULL

`CONCURRENTLY` · `IF NOT EXISTS` 로 건다. 만드는 동안 쓰기를 막지 않고, 중간에 끊겼거나 손으로 먼저
건 경우에도 다시 돌 수 있다(`20261107_0001` 과 같다).
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "20261205_0001"
down_revision: Union[str, None] = "20261201_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_TICK_INDEX = "ix_device_commands_aircon_tick_at"


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.create_index(
            _TICK_INDEX,
            "device_commands",
            ["aircon_id", "tick_at"],
            postgresql_where=sa.text("tick_at IS NOT NULL"),
            postgresql_concurrently=True,
            if_not_exists=True,
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.drop_index(_TICK_INDEX, table_name="device_commands", postgresql_concurrently=True, if_exists=True)
