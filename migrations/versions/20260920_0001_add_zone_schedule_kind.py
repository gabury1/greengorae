"""zone_schedules 에 kind 칸을 낸다 — setpoint_c 하나가 겸하던 뜻을 명시로 가른다

Revision ID: 20260920_0001
Revises: 20260916_0001
Create Date: 2026-09-20

**왜.** 지금까지 전환점의 뜻은 `setpoint_c` 하나가 암묵으로 겸했다 — 값이 있으면 그 온도로
켠다, 없으면 끈다. 다음 판(S3)에서 규칙(`RULE`) 전환점이 들어오면 `setpoint_c IS NULL` 이
"끄기"와 "규칙 구간" 둘 다를 가리키게 되어 값 하나로는 더 이상 못 가른다. 이 칸이 그 구분을
데이터로 세운다 — 규칙 자체(`rule` jsonb)는 이 판에서 안 더한다(그 판은 §3 조건 개수 합의를
기다린다), **종류만 먼저 명시한다.**

**이번 판(S1)엔 두 값뿐이다** — `SETPOINT`·`OFF`. `RULE` 은 다음 판이 `rule` 칸과 함께
더한다 — 그때 CHECK(`ck_zone_schedules_kind_value`)도 세 갈래로 늘어난다. 정본은 도메인
`ScheduleKind`(`app/core/domain/models/zone/enums/schedule_kind.py`)와 ORM
`ZoneScheduleRow.__table_args__`(D25)다.

**행위가 한 줄도 안 바뀐다.** `kind` 는 `setpoint_c` 에서 100% 계산되는 값이라
(`ZoneSchedule.kind` 가 그 계산을 진다), 이 칼럼을 채우는 것 자체가 새 사실을 만들지
않는다 — 옛 데이터를 다시 읽는 것뿐이다. 이 칼럼은 API 응답에도 요청에도 아직 안 나간다.

**세 단계다** — nullable 로 더하고 → 백필하고 → NOT NULL + CHECK 로 조인다. 표에 이미 행이
있는 채로 NOT NULL 칼럼을 바로 못 더해서다(기존 행엔 채울 값이 없다).

1. `kind` 를 nullable 로 더한다.
2. 백필: `setpoint_c IS NULL` 이면 `'OFF'`, 아니면 `'SETPOINT'` — 지금 코드가 이미
   그 둘을 그렇게 읽고 있으니(`ZoneSchedule` 모듈 docstring), 새로 세우는 값이 아니라
   이미 참인 사실을 칸에 옮겨 적는 것이다.
3. `kind` 를 NOT NULL 로 바꾸고 CHECK 둘을 건다 — 멤버십(`ck_zone_schedules_kind`, 목록에
   있나)과 짝(`ck_zone_schedules_kind_value`, `SETPOINT` 인데 온도가 없거나 `OFF` 인데
   온도가 있는 조합을 막는다)이다. ORM `_sql_values(ScheduleKind)` 관행과 짝을 맞추려
   둘로 갈랐다 — 실제 DB 반영은 이 마이그레이션이 그 시점 스냅샷 리터럴로 다시 적는다.

**적용 안전성.** 1은 nullable 이라 기존 행이 무엇이든 실패하지 않는다. 2는 UPDATE 라
표 크기만큼 시간이 들지만 잠그는 것은 이 표 하나이고, `zone_schedules` 는 매장 하나당
많아야 수십 행이라 무거울 표가 아니다. 3은 2가 전 행을 채운 뒤라 NOT NULL·CHECK 둘 다
그 자리에서 통과한다 — 백필과 조이기 사이에 새 행이 끼어들 창이 있으면 그 행은 아직
`kind` 가 없어 NOT NULL 이 막는데, 이 마이그레이션 하나가 한 트랜잭션(alembic 기본)이라
그 창이 없다.

NOTE **downgrade 는 안전하게 되돌린다.** `20260915_0002`(memo)나 `20260916_0001`(자정
백필)과 달리 이 칸은 **다른 칸의 사본이 아니라 계산값**이다 — 지워도 잃는 정보가 없다.
CHECK 를 먼저 떨어뜨리고 칼럼을 지운다.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20260920_0001"
down_revision: Union[str, None] = "20260916_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_TABLE = "zone_schedules"
_COLUMN = "kind"
_CONSTRAINT = "ck_zone_schedules_kind_value"
# 멤버십 CHECK — ORM `_sql_values(ScheduleKind)` 관행과 짝이다. 값을 손으로 나열하는
# 조합 CHECK(_CONSTRAINT)와 갈라 두는 이유는 도메인·ORM 쪽 주석과 같다: 하나는 목록
# 소속을, 하나는 `kind` 와 `setpoint_c` 의 관계를 잰다.
_MEMBERSHIP_CONSTRAINT = "ck_zone_schedules_kind"

# 이번 판의 스냅샷 리터럴이다 — 정본은 도메인 `ScheduleKind` 이고, 마이그레이션은 그 시점의
# 값을 다시 적는다(`20260915_0002` 의 `MAX_MEMO_LENGTH` 와 같은 근거 — 앱 코드를 import
# 하지 않는다).
SETPOINT = "SETPOINT"
OFF = "OFF"

# **자기 검증이 이중이다.** 이 UPDATE 뒤에 거는 CHECK(`ck_zone_schedules_kind_value`)가
# `kind='SETPOINT' ↔ setpoint_c IS NOT NULL`·`kind='OFF' ↔ setpoint_c IS NULL` 짝을 강제하고
# 이 표에는 그 둘뿐이므로, 이 CASE 문이 뒤집히거나 어긋나면 `alembic upgrade` 자체가 그
# 새 제약 앞에서 실패한다 — 잘못된 백필이 조용히 통과할 길이 없다
# (`tests/integration/test_zone_schedules_migration_db.py` 의 CHECK 왕복 테스트가 그 제약이
# 실제로 서 있는지를 잰다).
BACKFILL_SQL = f"""
    UPDATE {_TABLE}
       SET {_COLUMN} = CASE WHEN setpoint_c IS NULL THEN '{OFF}' ELSE '{SETPOINT}' END
     WHERE {_COLUMN} IS NULL
"""


def upgrade() -> None:
    op.add_column(_TABLE, sa.Column(_COLUMN, sa.Text(), nullable=True))
    op.execute(BACKFILL_SQL)
    op.alter_column(_TABLE, _COLUMN, nullable=False)
    op.create_check_constraint(
        _MEMBERSHIP_CONSTRAINT,
        _TABLE,
        f"{_COLUMN} IN ('{SETPOINT}', '{OFF}')",
    )
    op.create_check_constraint(
        _CONSTRAINT,
        _TABLE,
        f"({_COLUMN} = '{SETPOINT}' AND setpoint_c IS NOT NULL)"
        f" OR ({_COLUMN} = '{OFF}' AND setpoint_c IS NULL)",
    )


def downgrade() -> None:
    # 제약을 먼저 떨어뜨린다 — 칸을 지우면 딸려 사라지지만, 그 순서에 기대면 이 표에
    # 남는 제약이 무엇인지 문장만 보고는 답할 수 없다(`20260915_0002` 와 같은 규율).
    op.drop_constraint(_CONSTRAINT, _TABLE, type_="check")
    op.drop_constraint(_MEMBERSHIP_CONSTRAINT, _TABLE, type_="check")
    # 계산값이라 잃는 정보가 없다 — `setpoint_c` 하나로 언제든 다시 만들 수 있다
    # (모듈 docstring).
    op.drop_column(_TABLE, _COLUMN)
