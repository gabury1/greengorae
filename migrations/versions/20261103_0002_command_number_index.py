"""device_commands 에 (hub_id, cmd_id) 인덱스를 건다

Revision ID: 20261103_0002
Revises: 20261103_0001
Create Date: 2026-11-03

**왜.** ACK 는 허브와 번호로 명령을 찾는다. 지금은 `payload ->> 'mqtt_cmd_id'` 표현식 인덱스를
타는데, 번호가 칸(`cmd_id`)으로 옮겨 가면 조회도 이 인덱스로 옮겨 간다. 표현식 인덱스
`ix_device_commands_hub_mqtt_cmd_id` 는 payload 에서 번호를 걷어 내는 날 지운다.

    ix_device_commands_hub_cmd_id   (hub_id, cmd_id)

**`CONCURRENTLY` · `IF NOT EXISTS` 로 건다.** 까닭은 `20261019_0001` 과 같다 — 빌드 중 쓰기를
막지 않고, 끊겨도 다시 돌 수 있다. 앞 리비전과 나눈 것은 `autocommit_block` 에 들어가는 순간
앞 단계가 커밋되기 때문이다.
"""

from typing import Sequence, Union

from alembic import op


revision: str = "20261103_0002"
down_revision: Union[str, None] = "20261103_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_INDEX = "ix_device_commands_hub_cmd_id"


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.create_index(
            _INDEX,
            "device_commands",
            ["hub_id", "cmd_id"],
            postgresql_concurrently=True,
            if_not_exists=True,
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.drop_index(_INDEX, table_name="device_commands", postgresql_concurrently=True, if_exists=True)
