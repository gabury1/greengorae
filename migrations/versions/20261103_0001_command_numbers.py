"""device_commands 를 명령 장부 하나로 받을 자리를 넓힌다 — 번호 · 틱 시각 · 매장 칸, 설정 두 종류

Revision ID: 20261103_0001
Revises: 20261030_0001
Create Date: 2026-11-03

**왜.** 명령 장부가 둘이다 — 에어컨 명령은 `device_commands` 에, 허브 · 노드 설정 명령은
`runtime.command_logs` 에만 남는다. 둘을 `device_commands` 하나로 합친다(제어 워커 문서 W9).
이 리비전은 자리만 넓힌다. 칸을 채우는 코드는 다음 걸음들이 붙이고, 지금 코드는 한 줄도 안
바뀐다.

    cmd_id     integer  null   허브로 나간 MQTT 명령 번호. 1~65535 를 돈다
    tick_at    timestamptz null 자동 틱이 만든 명령이면 그 틱 시각
    store_id   uuid     null   기록하는 순간의 매장. 기기가 매장을 옮겨도 이력이 섞이지 않는다

- 번호는 smallint(끝 32767)에 안 들어가서 integer + CHECK 로 둔다.
- 채우기: 지금 행의 번호는 `payload->>'mqtt_cmd_id'` 에만 있다. 1~65535 의 정수일 때만 옮긴다.
- 종류에 `SET_PROTOCOL`(노드) · `RESET_HUB`(허브)를 더하고, 대상 칸 CHECK 도 같이 넓힌다.
  정본은 도메인 `CommandType` 과 ORM `DeviceCommandRow.__table_args__` 다.
- 기본 키를 `(id, created_at)` 으로 바꾼다. 명령 기록을 TimescaleDB 하이퍼테이블로 만들 때
  유니크 키에 시간 칸이 있어야 한다(제어 워커 W27). `device_commands.id` 를 가리키는 FK 는 없다.
- 판 문서: `2단계 — 제어 워커` ① · W4 · W9 · W27 · C-3.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision: str = "20261103_0001"
down_revision: Union[str, None] = "20261030_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_TABLE = "device_commands"
_CMD_ID = "cmd_id"
_TICK_AT = "tick_at"
_STORE_ID = "store_id"
_CMD_ID_RANGE = "ck_device_commands_cmd_id_range"
_STORE_FK = "fk_device_commands_store_id_stores"
_PRIMARY_KEY = "pk_device_commands"
_CMD_ID_MAX = 65535

_TYPE_CONSTRAINT = "ck_device_commands_command_type"
_NODE_TARGET = "ck_device_commands_node_target"
_HUB_TARGET = "ck_device_commands_hub_target"

_OLD_TYPES = ("IR_SEND", "IR_TIMING", "SET_INTERVAL", "RESET_NODE", "TEST", "HUB_STATUS")
_NEW_TYPES = (*_OLD_TYPES, "SET_PROTOCOL", "RESET_HUB")
_OLD_NODE_TYPES = ("SET_INTERVAL", "RESET_NODE", "TEST")
_NEW_NODE_TYPES = (*_OLD_NODE_TYPES, "SET_PROTOCOL")
_OLD_HUB_TYPES = ("HUB_STATUS",)
_NEW_HUB_TYPES = ("HUB_STATUS", "RESET_HUB")

BACKFILL_SQL = f"""
update {_TABLE}
set {_CMD_ID} = (payload ->> 'mqtt_cmd_id')::integer
where {_CMD_ID} is null
  and payload ->> 'mqtt_cmd_id' ~ '^[0-9]{{1,5}}$'
  and (payload ->> 'mqtt_cmd_id')::integer between 1 and {_CMD_ID_MAX}
"""


def _in(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def _replace_type_checks(
    types: tuple[str, ...], node_types: tuple[str, ...], hub_types: tuple[str, ...]
) -> None:
    for name in (_TYPE_CONSTRAINT, _NODE_TARGET, _HUB_TARGET):
        op.drop_constraint(name, _TABLE, type_="check")
    op.create_check_constraint(_TYPE_CONSTRAINT, _TABLE, f"command_type IN ({_in(types)})")
    op.create_check_constraint(
        _NODE_TARGET, _TABLE, f"command_type NOT IN ({_in(node_types)}) OR node_id IS NOT NULL"
    )
    op.create_check_constraint(
        _HUB_TARGET, _TABLE, f"command_type NOT IN ({_in(hub_types)}) OR hub_id IS NOT NULL"
    )


def upgrade() -> None:
    op.add_column(_TABLE, sa.Column(_CMD_ID, sa.Integer(), nullable=True))
    op.add_column(_TABLE, sa.Column(_TICK_AT, sa.DateTime(timezone=True), nullable=True))
    op.add_column(_TABLE, sa.Column(_STORE_ID, postgresql.UUID(as_uuid=True), nullable=True))
    op.create_check_constraint(
        _CMD_ID_RANGE, _TABLE, f"{_CMD_ID} IS NULL OR {_CMD_ID} BETWEEN 1 AND {_CMD_ID_MAX}"
    )
    op.create_foreign_key(_STORE_FK, _TABLE, "stores", [_STORE_ID], ["id"])
    op.execute(BACKFILL_SQL)
    _replace_type_checks(_NEW_TYPES, _NEW_NODE_TYPES, _NEW_HUB_TYPES)
    op.drop_constraint(_PRIMARY_KEY, _TABLE, type_="primary")
    op.create_primary_key(_PRIMARY_KEY, _TABLE, ["id", "created_at"])


def downgrade() -> None:
    # 새 두 종류의 행이 남아 있으면 옛 CHECK 를 다시 걸 수 없어 여기서 멈춘다 — 행을 지우는
    # 판단은 사람이 한다.
    op.drop_constraint(_PRIMARY_KEY, _TABLE, type_="primary")
    op.create_primary_key(_PRIMARY_KEY, _TABLE, ["id"])
    _replace_type_checks(_OLD_TYPES, _OLD_NODE_TYPES, _OLD_HUB_TYPES)
    op.drop_constraint(_STORE_FK, _TABLE, type_="foreignkey")
    op.drop_constraint(_CMD_ID_RANGE, _TABLE, type_="check")
    op.drop_column(_TABLE, _STORE_ID)
    op.drop_column(_TABLE, _TICK_AT)
    op.drop_column(_TABLE, _CMD_ID)
