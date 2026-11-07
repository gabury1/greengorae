"""화이트리스트 명령 종류 SET_WHITELIST 를 받는다

Revision ID: 20261105_0001
Revises: 20261104_0001
Create Date: 2026-11-05

**왜.** 화이트리스트도 다른 수동 명령처럼 `device_commands` 에 행을 남기고, 제어 워커가 그 행을
읽어 허브로 보낸다. 대상은 허브다.

- 되돌리면 `SET_WHITELIST` 행을 지운다. 옛 스키마는 그 종류를 담을 수 없다.
- 정본은 도메인 `CommandType` · `DeviceCommand.TARGET_BY_TYPE` 과 ORM `DeviceCommandRow.__table_args__` 다.
"""

from typing import Sequence, Union

from alembic import op


revision: str = "20261105_0001"
down_revision: Union[str, None] = "20261104_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_TABLE = "device_commands"
_TYPE_CONSTRAINT = "ck_device_commands_command_type"
_HUB_TARGET = "ck_device_commands_hub_target"

_ADDED = "SET_WHITELIST"
_TYPES = (
    "IR_SEND",
    "IR_TIMING",
    "SET_INTERVAL",
    "NODE_RESET",
    "TEST",
    "HUB_STATUS",
    "SET_PROTOCOL",
    "HUB_RESTART",
)
_HUB_TYPES = ("HUB_STATUS", "HUB_RESTART")


def _in(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def _replace_checks(types: tuple[str, ...], hub_types: tuple[str, ...]) -> None:
    for name in (_TYPE_CONSTRAINT, _HUB_TARGET):
        op.drop_constraint(name, _TABLE, type_="check")
    op.create_check_constraint(_TYPE_CONSTRAINT, _TABLE, f"command_type IN ({_in(types)})")
    op.create_check_constraint(
        _HUB_TARGET, _TABLE, f"command_type NOT IN ({_in(hub_types)}) OR hub_id IS NOT NULL"
    )


def upgrade() -> None:
    _replace_checks((*_TYPES, _ADDED), (*_HUB_TYPES, _ADDED))


def downgrade() -> None:
    op.execute(f"delete from {_TABLE} where command_type = '{_ADDED}'")
    _replace_checks(_TYPES, _HUB_TYPES)
