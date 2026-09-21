"""zone_schedules.rule 의 action 값도 CHECK 로 멤버십을 잰다

Revision ID: 20260921_0002
Revises: 20260921_0001
Create Date: 2026-09-21

**왜.** `20260921_0001` 이 세운 `ck_zone_schedules_rule_shape` 는 `comparison` 값의 멤버십
(`AT_LEAST`·`AT_MOST`)은 jsonpath 로 재면서 `action` 값의 멤버십(`SETPOINT`·`OFF`)은 아예
재지 않았다 — 적대 검수(2026-09-21)가 실측으로 잡았다: `action: "FAN"` 같은 값이 두
jsonpath 절(`SETPOINT`면 `setpoint_c` 있어야 한다 · `OFF`면 없어야 한다) 어디에도 안 걸려
그냥 통과했다. 그 통과가 바로 이 판이 닫는 구멍이다.

**닫는 것은 `action` 멤버십 구멍 하나다.** `threshold_c` 소수 · 하한(AT_MOST)이
상한(AT_LEAST) 이상으로 역전 · 조건 키 누락 — `20260921_0001` 의 docstring이 "셋" 이라고
적은 그 목록에 `action` 멤버십은 없었는데도 실제로는 CHECK 가 못 잡고 있었다. 이 판이 그
구멍을 닫는다.

NOTE (정정, S5 검수 4번, 2026-09-21) **"닫고 나면 도메인만 잡는 것이 정확히 셋" 이라는
이 자리의 원래 주장은 틀렸다.** `action` 멤버십 하나를 닫아도 도메인만 잡는 것은 셋으로
안 줄어든다 — 재실측 결과 그 수는 애초에 열하나였다(근거는 `20260921_0001` 모듈
docstring 의 재정정 NOTE, 그리고 `tests/integration/test_zone_schedules_migration_db.py`
의 `test_rule_shape_lets_the_eleven_domain_only_cases_through`). `action` 멤버십은
그 열하나 중 하나가 아니라 **별도의 넷째 구멍**이었고(이 판이 닫는다), 닫아도 나머지
열하나는 그대로 도메인의 몫으로 남는다.

**드롭·재생성 하나뿐이다.** `ck_zone_schedules_rule_shape` 를 드롭하고, `comparison` 절
바로 다음에 같은 모양의 `action` 멤버십 절 하나를 끼워 다시 만든다. 나머지 절은 그대로다.

**적용 안전성.** `kind='RULE'` 행이 아직 0건이다(`20260921_0001` 의 downgrade 가드가 재는
바로 그 질의로 확인, 2026-09-21). `rule IS NULL` 행은 이 CHECK 의 첫 갈래(`rule IS NULL
OR (...)`)로 그대로 통과하므로 기존 행은 전혀 영향이 없다.

로컬 `tempio-postgres`(PostgreSQL 17)에 실제로 걸어 확인했다: `action: "SETPOINT"`·
`action: "OFF"` 는 그대로 통과하고 `action: "FAN"` 은 새로 거절된다(2026-09-21 실측).
"""

from typing import Sequence, Union

from alembic import op

revision: str = "20260921_0002"
down_revision: Union[str, None] = "20260921_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_TABLE = "zone_schedules"
_COLUMN = "rule"
_SHAPE_CONSTRAINT = "ck_zone_schedules_rule_shape"

# 사장님이 고르는 온도의 상식 범위. 정본은 도메인(`ZoneSchedule.MIN/MAX_SETPOINT_C` ·
# `ZoneScheduleRule.MIN/MAX_RULE_SETPOINT_C`) — 이 리터럴은 이 마이그레이션이 적용되던
# 시점의 스냅샷이다(`20260921_0001` 과 같은 값).
MIN_SETPOINT_C = 18
MAX_SETPOINT_C = 30

_OLD_SHAPE_SQL = (
    f"{_COLUMN} IS NULL OR ("
    f"jsonb_typeof({_COLUMN}) = 'object'"
    f" AND {_COLUMN} ?& array['rules'] AND {_COLUMN} - 'rules' = '{{}}'::jsonb"
    f" AND jsonb_typeof({_COLUMN}->'rules') = 'array'"
    f" AND jsonb_array_length({_COLUMN}->'rules') BETWEEN 1 AND 2"
    f' AND NOT {_COLUMN} @? \'$.rules[*] ? (@.comparison != "AT_LEAST" && @.comparison != "AT_MOST")\''
    f" AND NOT {_COLUMN} @? '$.rules[*] ? (@.threshold_c.type() != \"number\")'"
    f' AND NOT {_COLUMN} @? \'$.rules[*] ? (@.action == "SETPOINT" && !(@.setpoint_c.type() == "number"))\''
    f' AND NOT {_COLUMN} @? \'$.rules[*] ? (@.action == "OFF" && @.setpoint_c.type() == "number")\''
    f' AND NOT {_COLUMN} @? \'$.rules[*] ? (@.setpoint_c.type() == "number"'
    f" && (@.setpoint_c < {MIN_SETPOINT_C} || @.setpoint_c > {MAX_SETPOINT_C}))'"
    f")"
)

_NEW_SHAPE_SQL = (
    f"{_COLUMN} IS NULL OR ("
    f"jsonb_typeof({_COLUMN}) = 'object'"
    f" AND {_COLUMN} ?& array['rules'] AND {_COLUMN} - 'rules' = '{{}}'::jsonb"
    f" AND jsonb_typeof({_COLUMN}->'rules') = 'array'"
    f" AND jsonb_array_length({_COLUMN}->'rules') BETWEEN 1 AND 2"
    f' AND NOT {_COLUMN} @? \'$.rules[*] ? (@.comparison != "AT_LEAST" && @.comparison != "AT_MOST")\''
    f' AND NOT {_COLUMN} @? \'$.rules[*] ? (@.action != "SETPOINT" && @.action != "OFF")\''
    f" AND NOT {_COLUMN} @? '$.rules[*] ? (@.threshold_c.type() != \"number\")'"
    f' AND NOT {_COLUMN} @? \'$.rules[*] ? (@.action == "SETPOINT" && !(@.setpoint_c.type() == "number"))\''
    f' AND NOT {_COLUMN} @? \'$.rules[*] ? (@.action == "OFF" && @.setpoint_c.type() == "number")\''
    f' AND NOT {_COLUMN} @? \'$.rules[*] ? (@.setpoint_c.type() == "number"'
    f" && (@.setpoint_c < {MIN_SETPOINT_C} || @.setpoint_c > {MAX_SETPOINT_C}))'"
    f")"
)


def upgrade() -> None:
    op.drop_constraint(_SHAPE_CONSTRAINT, _TABLE, type_="check")
    op.create_check_constraint(_SHAPE_CONSTRAINT, _TABLE, _NEW_SHAPE_SQL)


def downgrade() -> None:
    op.drop_constraint(_SHAPE_CONSTRAINT, _TABLE, type_="check")
    op.create_check_constraint(_SHAPE_CONSTRAINT, _TABLE, _OLD_SHAPE_SQL)
