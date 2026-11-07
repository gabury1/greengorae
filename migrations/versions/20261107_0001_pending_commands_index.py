"""device_commands 에 PENDING 행만 담는 created_at 인덱스를 건다

Revision ID: 20261107_0001
Revises: 20261105_0001
Create Date: 2026-11-07

**왜.** 와치독이 1분마다 「기록된 지 60초가 넘었는데 아직 PENDING 인 명령」을 고른다
(`DeviceCommandRepository.find_unsent`). `device_commands` 에는 `created_at` 만으로 타는 인덱스가
없어 이 조회가 표 전체를 훑는다. PENDING 은 보내면 금방 빠지는 상태라, 그 행만 담으면 인덱스가 작다.

    ix_device_commands_pending_created_at   (created_at) WHERE status = 'PENDING'

**`CONCURRENTLY` · `IF NOT EXISTS` 로 건다.** 까닭은 `20261019_0001` 과 같다 — 빌드 중 쓰기를
막지 않고, 끊겨도 다시 돌 수 있다.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "20261107_0001"
down_revision: Union[str, None] = "20261105_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_INDEX = "ix_device_commands_pending_created_at"


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.create_index(
            _INDEX,
            "device_commands",
            ["created_at"],
            postgresql_where=sa.text("status = 'PENDING'"),
            postgresql_concurrently=True,
            if_not_exists=True,
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.drop_index(_INDEX, table_name="device_commands", postgresql_concurrently=True, if_exists=True)
