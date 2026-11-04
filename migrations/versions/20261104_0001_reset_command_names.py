"""리셋 두 명령의 이름을 펌웨어가 받는 이름으로 바꾼다

Revision ID: 20261104_0001
Revises: 20261103_0002
Create Date: 2026-11-04

**왜.** 저장 이름과 허브로 나가는 이름이 달랐고, 나가는 이름은 펌웨어가 받는 이름과도 달랐다.

    노드 리셋     RESET_NODE → NODE_RESET     (옛 발행 이름 RESET)
    허브 재시작   RESET_HUB  → HUB_RESTART    (옛 발행 이름 HUB_RESET)

펌웨어(develop)는 `NODE_RESET` · `HUB_RESTART` 만 받는다. 이제 저장 이름이 그대로 나간다.
동사가 다른 것은 하는 일이 달라서다. 노드 리셋은 level 에 따라 페어링 · 저장값까지 지우고,
허브 재시작은 다시 켜기만 한다.

- 행이 있으면 이름도 바꾼다. 운영에는 두 종류의 행이 없다(2026-11-04 조회).
- 정본은 도메인 `CommandType` 과 ORM `DeviceCommandRow.__table_args__` 다.
"""

from typing import Sequence, Union

from alembic import op


revision: str = "20261104_0001"
down_revision: Union[str, None] = "20261103_0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_TABLE = "device_commands"
_TYPE_CONSTRAINT = "ck_device_commands_command_type"
_NODE_TARGET = "ck_device_commands_node_target"
_HUB_TARGET = "ck_device_commands_hub_target"

# 옛 이름 → 새 이름
RENAMES: dict[str, str] = {"RESET_NODE": "NODE_RESET", "RESET_HUB": "HUB_RESTART"}

_OTHER_TYPES = ("IR_SEND", "IR_TIMING", "SET_INTERVAL", "TEST", "HUB_STATUS", "SET_PROTOCOL")
_OTHER_NODE_TYPES = ("SET_INTERVAL", "TEST", "SET_PROTOCOL")
_OTHER_HUB_TYPES = ("HUB_STATUS",)


def _in(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def _switch(names: dict[str, str]) -> None:
    """CHECK 셋을 내리고, 행의 이름을 `names` 대로 바꾼 뒤, 바뀐 이름으로 CHECK 를 다시 건다."""
    node_reset, hub_restart = names["RESET_NODE"], names["RESET_HUB"]
    for name in (_TYPE_CONSTRAINT, _NODE_TARGET, _HUB_TARGET):
        op.drop_constraint(name, _TABLE, type_="check")
    for old, new in RENAMES.items():
        source, target = (old, new) if names[old] == new else (new, old)
        op.execute(f"update {_TABLE} set command_type = '{target}' where command_type = '{source}'")
    op.create_check_constraint(
        _TYPE_CONSTRAINT, _TABLE, f"command_type IN ({_in((*_OTHER_TYPES, node_reset, hub_restart))})"
    )
    op.create_check_constraint(
        _NODE_TARGET,
        _TABLE,
        f"command_type NOT IN ({_in((*_OTHER_NODE_TYPES, node_reset))}) OR node_id IS NOT NULL",
    )
    op.create_check_constraint(
        _HUB_TARGET,
        _TABLE,
        f"command_type NOT IN ({_in((*_OTHER_HUB_TYPES, hub_restart))}) OR hub_id IS NOT NULL",
    )


def upgrade() -> None:
    _switch(RENAMES)


def downgrade() -> None:
    _switch({old: old for old in RENAMES})
