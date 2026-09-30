"""zone_schedules 의 종류 CHECK 둘을 넷째 값 MANUAL 까지 받게 다시 세운다

Revision ID: 20260930_0001
Revises: 20260922_0002
Create Date: 2026-09-30

**왜.** 전환점 종류에 `MANUAL`(자동제어 중지)이 더해진다 — 그 구간에는 서버가 끄기도
온도도 쏘지 않는다. `MANUAL` 은 `OFF` 와 값 모양이 같다(`setpoint_c`·`rule` 이 둘 다
`NULL`) — 둘을 가르는 것은 `kind` 칸 하나라, 그 칸의 멤버십과 짝 CHECK 가 이 값을 받아야
저장된다.

**한 단계다.** `ck_zone_schedules_kind`(멤버십)·`ck_zone_schedules_kind_value`(짝)를
드롭하고 `MANUAL` 을 포함한 네 갈래로 다시 만든다. 컬럼 추가도 백필도 없다 —
`ck_zone_schedules_rule_shape` 는 `rule IS NULL` 을 통과시키므로 손대지 않는다.

**적용 안전성.** 기존 행은 전부 `SETPOINT`·`OFF`·`RULE` 이라 새 CHECK 의 앞 세 갈래 중
하나를 그대로 만족한다. 트랜잭션 하나(alembic 기본)라 드롭과 재생성 사이에 새 행이
끼어들 창이 없다. 이 마이그레이션 자체는 기존 행을 한 톨도 안 건드린다.

NOTE **downgrade 는 `kind='MANUAL'` 행이 남아 있으면 멈춘다.** 그 행을 지우면 사장님이
세운 구간이 사라지고, `OFF` 로 바꾸면 아무것도 안 쏘기로 한 시간대에 끄기 명령이 나간다
(`20260921_0001` 과 같은 판단). 그래서 `MANUAL` 행 개수를 세어 1 이상이면 이유를 적은
예외로 멈추고, 0 이면 세 갈래 CHECK 로 되돌린다. 되돌리려는 사람이 먼저 확인할 질의:
    select count(*) from zone_schedules where kind = 'MANUAL';
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20260930_0001"
down_revision: Union[str, None] = "20260922_0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_TABLE = "zone_schedules"
_MEMBERSHIP_CONSTRAINT = "ck_zone_schedules_kind"
_PAIR_CONSTRAINT = "ck_zone_schedules_kind_value"

# 어휘는 앱 코드(`ScheduleKind`)에서 읽지 않고 리터럴로 적는다 — 이 파일은 적용되던
# 시점의 스냅샷이라, 어휘가 나중에 바뀌어도 이 리비전이 세우는 제약은 그대로여야 한다.
SETPOINT = "SETPOINT"
OFF = "OFF"
RULE = "RULE"
MANUAL = "MANUAL"

_THREE_WAY_PAIR_SQL = (
    f"(kind = '{SETPOINT}' AND setpoint_c IS NOT NULL AND rule IS NULL)"
    f" OR (kind = '{OFF}' AND setpoint_c IS NULL AND rule IS NULL)"
    f" OR (kind = '{RULE}' AND setpoint_c IS NULL AND rule IS NOT NULL)"
)
_FOUR_WAY_PAIR_SQL = f"{_THREE_WAY_PAIR_SQL} OR (kind = '{MANUAL}' AND setpoint_c IS NULL AND rule IS NULL)"


def upgrade() -> None:
    op.drop_constraint(_PAIR_CONSTRAINT, _TABLE, type_="check")
    op.drop_constraint(_MEMBERSHIP_CONSTRAINT, _TABLE, type_="check")
    op.create_check_constraint(
        _MEMBERSHIP_CONSTRAINT,
        _TABLE,
        f"kind IN ('{SETPOINT}', '{OFF}', '{RULE}', '{MANUAL}')",
    )
    op.create_check_constraint(_PAIR_CONSTRAINT, _TABLE, _FOUR_WAY_PAIR_SQL)


def downgrade() -> None:
    manual_rows = (
        op.get_bind().execute(sa.text(f"select count(*) from {_TABLE} where kind = '{MANUAL}'")).scalar_one()
    )
    if manual_rows:
        raise RuntimeError(
            f"{_TABLE} 에 kind='{MANUAL}' 행이 {manual_rows}건 있어 세 갈래 제약으로 되돌릴 수"
            " 없다. 이 마이그레이션은 그 행을 지우거나 다른 종류로 바꾸지 않는다 — 지우면"
            " 사장님이 세운 구간이 사라지고, 끄기로 바꾸면 아무것도 안 쏘기로 한 시간대에 끄기"
            " 명령이 나간다. 그 행을 어떻게 할지 사람이 먼저 정한 뒤 다시 되돌린다."
        )
    op.drop_constraint(_PAIR_CONSTRAINT, _TABLE, type_="check")
    op.drop_constraint(_MEMBERSHIP_CONSTRAINT, _TABLE, type_="check")
    op.create_check_constraint(
        _MEMBERSHIP_CONSTRAINT,
        _TABLE,
        f"kind IN ('{SETPOINT}', '{OFF}', '{RULE}')",
    )
    op.create_check_constraint(_PAIR_CONSTRAINT, _TABLE, _THREE_WAY_PAIR_SQL)
