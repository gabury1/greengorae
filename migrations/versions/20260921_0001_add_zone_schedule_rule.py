"""zone_schedules 에 rule 을 낸다 — 세 번째 전환점 종류 RULE 이 조건을 싣는 칸

Revision ID: 20260921_0001
Revises: 20260920_0001
Create Date: 2026-09-21

**왜.** `20260920_0001` 이 `kind` 칸으로 전환점 종류를 명시했지만 그 판은 두 값(`SETPOINT`·
`OFF`)만 다뤘다 — 규칙 자체는 §3 조건 개수 합의를 기다렸다. 이 판이 세 번째 값 `RULE` 과
그 값이 싣는 조건 목록(`rule` jsonb)을 함께 연다. `RULE` 도 `SETPOINT`처럼 `setpoint_c` 가
`NULL` 이라(조건이 실온을 보고 값을 정하지, 전환점 자체가 값을 들지 않는다) `kind` 없이는
`OFF` 와 못 가른다는 사정은 `20260920_0001` 이 이미 적어 뒀다.

**행위가 바뀐다 — S1·S2 와 다르다.** `kind='RULE'` 은 오늘 저장되는 행이 하나도 없으므로
백필이 없고, 이 마이그레이션 자체는 기존 행을 한 톨도 안 건드린다. 다만 **이 판 뒤로는
`RULE` 전환점을 실제로 저장할 수 있다** — 저장 가능해지는 것 자체가 이 판이 여는 새
행위다. 판정(발사기)이 그 값을 실제로 쓰는 것은 다음 판(S4)이다.

**세 단계다.**

1. `rule` 을 nullable jsonb 로 더한다. `none_as_null=True` ORM 선언과 짝을 맞춰
   `server_default` 를 안 둔다 — 이 칸을 쓰는 첫 쓰기는 항상 앱(`.values()`)을 지난다.
2. `ck_zone_schedules_kind`(멤버십)·`ck_zone_schedules_kind_value`(짝)를 드롭하고
   `RULE` 을 포함한 세 갈래로 다시 만든다. 멤버십은 `IN (...)` 목록에 `'RULE'` 을 더하면
   그만이지만, 짝은 `rule` 칸이 새로 끼어들어 세 조합(`SETPOINT`+온도 · `OFF`+빈칸 ·
   `RULE`+조건)의 OR 로 다시 쓴다 — 어느 한 조합도 `setpoint_c`·`rule` 이 동시에 차는
   것을 허용하지 않는다(완전 배타, 정본 문서 §3 "`setpoint_c` 와 `rule` 은 완전
   배타적이다").
3. `ck_zone_schedules_rule_shape` 를 새로 건다 — `rule` 이 있으면 그 모양(조건 1~2개,
   비교·기준값·행동·값 칸)을 jsonpath 로 잰다. 이 SQL 은 로컬 `tempio-postgres`
   (PostgreSQL 17)에 실제로 걸어 열여덟 가지를 넣어 실측한 것을 그대로 옮긴다(정본 문서
   §3) — `threshold_c` 소수·하한(AT_MOST) 역전·조건 키 누락은 이 CHECK 가 못 잡고
   도메인(`ZoneScheduleRule`)이 잡는다.

   NOTE (정정, 2026-09-21) **이 판이 세운 CHECK 는 넷째 구멍도 갖고 있었다.** `action`
   값의 멤버십(`SETPOINT`·`OFF`)을 재는 jsonpath 절이 없어서 `action: "FAN"` 같은 값이
   그냥 통과했다 — 위 목록에는 없던 구멍이다(적대 검수가 실측으로 잡았다). `20260921_0002`
   가 `action` 멤버십 절을 더해 닫았다.

   NOTE (재정정, S5 검수 4번, 2026-09-21) **"도메인만 잡는 것" 의 수 자체가 처음부터
   틀렸다.** 위에서 "셋" 이라 적은 목록(`threshold_c` 소수·하한 역전·조건 키 누락)
   말고도 이 CHECK 를 그냥 지나가는 것이 여덟 더 있다 — `AT_LEAST` 둘·`AT_MOST` 둘·`id`
   빈 문자열·`id` 중복·조건 안의 모르는 키·`setpoint_c` 소수·`id` 가 문자열이 아님·
   `rules` 원소가 객체가 아님. 합쳐서 **열하나**다(재실측 확인, `tests/integration/
   test_zone_schedules_migration_db.py` 의 `test_rule_shape_lets_the_eleven_domain_only_
   cases_through`). 이 CHECK 는 상한·하한 짝(`comparison`)·행동 멤버십(`action`)·
   `threshold_c`·`setpoint_c` 의 **타입**(숫자인가)과 SETPOINT/OFF 짝, 그리고 `setpoint_c`
   범위만 잰다 — `id`·조건 개수 상한(AT_LEAST/AT_MOST 각 최대 1개)·조건 안의 모르는
   키·정수 여부는 처음부터 이 CHECK 의 범위 밖이었다. 도메인이 그 전부를 잡는다.

**적용 안전성.** 1은 nullable 이라 기존 행이 무엇이든 실패하지 않는다. 2·3 은 드롭 뒤
다시 거는 CHECK 뿐이고 백필이 없다 — 기존 행은 전부 `SETPOINT`·`OFF` 이고 `rule` 은
전부 `NULL` 이라 새 CHECK 세 갈래의 첫 두 갈래 중 하나를 그대로 만족한다. 트랜잭션
하나(alembic 기본)라 드롭과 재생성 사이에 새 행이 끼어들 창이 없다.

NOTE **downgrade 는 `kind='RULE'` 행이 남아 있으면 멈춘다.** 넉넉히 잡아도 이 판 뒤로
저장된 `RULE` 행은 규칙 그 자체다 — 지우면 사장님이 적은 조건이 사라지고, 다른 값으로
바꾸면 시간표가 거짓을 말한다(`20260914_0001` 과 같은 판단). 그래서 `RULE` 행 개수를
세어 1 이상이면 이유를 적은 예외로 멈추고, 0 이면 두 갈래 CHECK 와 `rule` 칼럼을
되돌린다. 되돌리려는 사람이 먼저 확인할 질의:
    select count(*) from zone_schedules where kind = 'RULE';
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB


revision: str = "20260921_0001"
down_revision: Union[str, None] = "20260920_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_TABLE = "zone_schedules"
_COLUMN = "rule"
_MEMBERSHIP_CONSTRAINT = "ck_zone_schedules_kind"
_PAIR_CONSTRAINT = "ck_zone_schedules_kind_value"
_SHAPE_CONSTRAINT = "ck_zone_schedules_rule_shape"

SETPOINT = "SETPOINT"
OFF = "OFF"
RULE = "RULE"

# 사장님이 고르는 온도의 상식 범위. 도메인 `ZoneSchedule.MIN/MAX_SETPOINT_C` ·
# `ZoneScheduleRule.MIN/MAX_RULE_SETPOINT_C` 와 같은 값이다(정본은 그쪽 — 이 리터럴은
# 이 마이그레이션이 적용되던 시점의 스냅샷이다).
MIN_SETPOINT_C = 18
MAX_SETPOINT_C = 30

_PAIR_SQL = (
    f"(kind = '{SETPOINT}' AND setpoint_c IS NOT NULL AND {_COLUMN} IS NULL)"
    f" OR (kind = '{OFF}' AND setpoint_c IS NULL AND {_COLUMN} IS NULL)"
    f" OR (kind = '{RULE}' AND setpoint_c IS NULL AND {_COLUMN} IS NOT NULL)"
)

_SHAPE_SQL = (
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


def upgrade() -> None:
    op.add_column(_TABLE, sa.Column(_COLUMN, JSONB(none_as_null=True), nullable=True))

    op.drop_constraint(_PAIR_CONSTRAINT, _TABLE, type_="check")
    op.drop_constraint(_MEMBERSHIP_CONSTRAINT, _TABLE, type_="check")
    op.create_check_constraint(
        _MEMBERSHIP_CONSTRAINT,
        _TABLE,
        f"kind IN ('{SETPOINT}', '{OFF}', '{RULE}')",
    )
    op.create_check_constraint(_PAIR_CONSTRAINT, _TABLE, _PAIR_SQL)
    op.create_check_constraint(_SHAPE_CONSTRAINT, _TABLE, _SHAPE_SQL)


def downgrade() -> None:
    rule_rows = (
        op.get_bind().execute(sa.text(f"select count(*) from {_TABLE} where kind = '{RULE}'")).scalar_one()
    )
    if rule_rows:
        raise RuntimeError(
            f"{_TABLE} 에 kind='{RULE}' 행이 {rule_rows}건 있어 두 갈래 제약으로 되돌릴 수"
            " 없다. 이 마이그레이션은 그 행을 지우거나 다른 종류로 바꾸지 않는다 — 지우거나"
            " 바꾸면 사장님이 적은 규칙 조건이 사라지거나 시간표가 거짓을 말한다. 그 행을"
            " 어떻게 할지 사람이 먼저 정한 뒤 다시 되돌린다."
        )
    op.drop_constraint(_SHAPE_CONSTRAINT, _TABLE, type_="check")
    op.drop_constraint(_PAIR_CONSTRAINT, _TABLE, type_="check")
    op.drop_constraint(_MEMBERSHIP_CONSTRAINT, _TABLE, type_="check")
    op.create_check_constraint(
        _MEMBERSHIP_CONSTRAINT,
        _TABLE,
        f"kind IN ('{SETPOINT}', '{OFF}')",
    )
    op.create_check_constraint(
        _PAIR_CONSTRAINT,
        _TABLE,
        f"(kind = '{SETPOINT}' AND setpoint_c IS NOT NULL) OR (kind = '{OFF}' AND setpoint_c IS NULL)",
    )
    op.drop_column(_TABLE, _COLUMN)
