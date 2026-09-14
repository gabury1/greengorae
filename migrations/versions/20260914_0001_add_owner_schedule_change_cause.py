"""zone_schedule_changes.cause 에 'OWNER' 를 허용한다 — 점주가 앱에서 고친 이력

Revision ID: 20260914_0001
Revises: 20260821_0003
Create Date: 2026-09-14

**왜.** 점주가 앱 편집 창구로 시간표를 직접 고칠 수 있게 되면, 그 이력을 운영자 편집
(`OPERATOR`)과 같은 값으로 남길 수 없다. 사장님 눈에 *"우리가 고친 것"* 과 *"자기가 고친
것"* 이 갈려야 하고, 한 값이면 추적 목록이 둘을 못 가른다. 도메인 `ScheduleChangeCause` 는
`OWNER` 를 들고 ORM CHECK 도 그 enum 에서 조립되지만(`orm/zone_schedule_change.py` 의
`_sql_values`), DB 제약은 `20260821_0003` 이 리터럴로 박은 넷에 머물러 있어 `OWNER` 행이
CheckViolation 으로 막힌다.

**어휘 리터럴에 대하여.** 아래 값 목록은 마이그레이션이 **그 시점의 스냅샷**이라 앱 코드를
import 하지 않고 다시 적는다(`20260821_0003` 과 같은 근거다).

**적용 안전성.** 허용 값을 **넓히는** 방향이라 기존 행이 무엇이든 upgrade 는 실패하지 않는다.
백필도 없다 — 이 값을 들 행은 점주 편집 창구가 처음 만든다.

NOTE **downgrade 는 `OWNER` 행이 하나라도 있으면 멈춘다.** 넷짜리 제약은 그 행을 받을 수
없으므로, 복원하려면 그 행을 지우거나 다른 값으로 바꿔야 한다. 둘 다 이 마이그레이션이
대신 고를 일이 아니다 — 지우면 *"사장님이 고친 것"* 의 흔적이 사라지고, `OPERATOR` 로
바꾸면 이력이 *"우리가 고쳤다"* 는 거짓을 말한다. 그래서 행을 건드리지 않고 개수를 세어
1 이상이면 이유를 적은 예외로 멈추고, 0 이면 넷짜리 제약으로 되돌린다. 되돌리려는 사람이
먼저 확인할 질의:
    select count(*) from zone_schedule_changes where cause = 'OWNER';
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20260914_0001"
down_revision: Union[str, None] = "20260821_0003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_TABLE = "zone_schedule_changes"
_CONSTRAINT = "ck_zone_schedule_changes_cause"

NEW_CAUSES = "('FEEDBACK', 'FEEDBACK_EXPAND', 'OPERATOR', 'MIGRATION', 'OWNER')"
OLD_CAUSES = "('FEEDBACK', 'FEEDBACK_EXPAND', 'OPERATOR', 'MIGRATION')"


def upgrade() -> None:
    op.drop_constraint(_CONSTRAINT, _TABLE, type_="check")
    op.create_check_constraint(_CONSTRAINT, _TABLE, f"cause IN {NEW_CAUSES}")


def downgrade() -> None:
    owner_rows = (
        op.get_bind().execute(sa.text(f"select count(*) from {_TABLE} where cause = 'OWNER'")).scalar_one()
    )
    if owner_rows:
        raise RuntimeError(
            f"{_TABLE} 에 cause='OWNER' 행이 {owner_rows}건 있어 넷짜리 제약"
            f"({_CONSTRAINT})을 복원할 수 없다. 이 마이그레이션은 그 행을 지우거나 다른 값으로"
            " 바꾸지 않는다 — 지우면 점주가 고친 흔적이 사라지고, 바꾸면 이력이 거짓을 말한다."
            " 그 행을 어떻게 할지 사람이 먼저 정한 뒤 다시 되돌린다."
        )
    op.drop_constraint(_CONSTRAINT, _TABLE, type_="check")
    op.create_check_constraint(_CONSTRAINT, _TABLE, f"cause IN {OLD_CAUSES}")
