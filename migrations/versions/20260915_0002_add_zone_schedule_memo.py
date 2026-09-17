"""zone_schedules 에 메모 칸을 낸다 — 전환점 하나에 *"왜 이 온도인가"*

Revision ID: 20260915_0002
Revises: 20260915_0001
Create Date: 2026-09-15

**왜.** 온도 바꾸기 시트에서 사장님이 그 전환점에 왜 그 온도를 골랐는지를 적는다
(*"점심 손님 몰릴 때라 1도 낮춤"*). 메모가 **전환점에 붙는 이유는 저장 단위가 전환점**
이어서다 — 존에 붙이면 *"이 시각에는 왜"* 를 못 적고, 요일에 붙이면 같은 요일의 전환점
둘이 한 문장을 나눠 갖는다.

**새 표도 새 창구도 서지 않는다.** 이미 있는 시간표 조회·저장
(`GET`·`PATCH /mobile/zones/{zone_id}/schedule` 과 그 대시보드 갈래)이 이 칸을 실어 나른다.

**적용 안전성.** nullable 칸을 **더하는** 방향이라 기존 행이 무엇이든 upgrade 는 실패하지
않는다. 백필도 없다 — 안 적은 전환점이 정상이고 NULL 이 그 뜻이다(빈 문자열과 갈린다).

**길이 상한을 CHECK 으로 재고 타입에는 안 박는다.** 이 레포의 문자열 컬럼은 전부 `text` 다
— varchar(n) 을 쓰면 이 표만 다른 어휘를 쓰게 되고, 상한을 옮기는 날 타입 변경
마이그레이션이 된다. 아래 숫자는 마이그레이션이 **그 시점의 스냅샷**이라 앱 코드를
import 하지 않고 다시 적는다(`20260915_0001` 과 같은 근거다). 정본은 도메인
`ZoneSchedule.MAX_MEMO_LENGTH` 이고 ORM CHECK 이 거기서 조립된다.

NOTE **downgrade 는 적힌 메모를 전부 없앤다.** 칸을 지우는 것이라 그 안의 문장이 함께
사라지고, 다시 upgrade 해도 빈 칸으로 돌아온다 — 이 칸의 값은 다른 표에 사본이 없다
(이력 `zone_schedule_changes` 는 좌표와 온도만 복사한다). 되돌리려는 사람이 먼저 확인할
질의, 그리고 살릴 셈이면 그 결과를 먼저 어딘가로 옮겨 둘 것:
    select count(*) from zone_schedules where memo is not null;
    select zone_id, iso_weekday, at, memo from zone_schedules where memo is not null;
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20260915_0002"
down_revision: Union[str, None] = "20260915_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_TABLE = "zone_schedules"
_COLUMN = "memo"
_CONSTRAINT = "ck_zone_schedules_memo_length"

MAX_MEMO_LENGTH = 200


def upgrade() -> None:
    op.add_column(_TABLE, sa.Column(_COLUMN, sa.Text(), nullable=True))
    # `IS NULL OR` 가 앞에 서야 안 적은 전환점이 통과한다 — 그것이 이 칸의 대부분이다.
    op.create_check_constraint(
        _CONSTRAINT, _TABLE, f"{_COLUMN} IS NULL OR char_length({_COLUMN}) <= {MAX_MEMO_LENGTH}"
    )


def downgrade() -> None:
    # 제약을 먼저 떨어뜨린다 — 칸을 지우면 딸려 사라지지만, 그 순서에 기대면 이 표에
    # 남는 제약이 무엇인지 문장만 보고는 답할 수 없다.
    op.drop_constraint(_CONSTRAINT, _TABLE, type_="check")
    # **적힌 메모가 여기서 사라진다**(모듈 docstring 의 NOTE). 다른 표에 사본이 없다.
    op.drop_column(_TABLE, _COLUMN)
