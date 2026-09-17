"""comfort_feedback.feedback_type 을 방향 어휘 둘로 좁힌다 — STEP_DOWN·STEP_UP

Revision ID: 20260915_0001
Revises: 20260914_0001
Create Date: 2026-09-15

**왜.** 앱 버튼이 체감(*"더워요·추워요"*)을 묻는 자리에서 방향(*"1도 내리기·1도 올리기"*)을
누르는 자리로 바뀌었고, `PAUSE_AUTOMATION` 은 받을 화면도 그 값을 읽는 경로도 없어졌다.
도메인 `FeedbackType` 은 `STEP_DOWN`·`STEP_UP` 둘만 들고 ORM CHECK 도 그 둘을 미러링하는데,
DB 제약은 `20260606_0001` 이 리터럴로 박은 셋에 머물러 있다. 저장된 행을 읽는 경로가 값에서
엔티티를 세우므로(`FeedbackType(row["feedback_type"])`), 옛 값이 한 행이라도 남아 있으면
읽는 순간 터진다 — 그래서 제약만 좁히지 않고 **행까지 새 어휘로 옮긴다.**

**어휘 리터럴에 대하여.** 아래 값 목록은 마이그레이션이 **그 시점의 스냅샷**이라 앱 코드를
import 하지 않고 다시 적는다(`20260914_0001` 과 같은 근거다).

**적용 순서가 넷이다.** 제약을 먼저 떨어뜨리지 않으면 셋짜리 CHECK 가 새 값을 막고, 행을
옮기기 전에 새 제약을 세우면 옛 값이 그 제약을 막는다.

1. `ck_comfort_feedback_feedback_type` 드롭
2. `PAUSE_AUTOMATION` 행 DELETE — **지운 수를 세어 로그로 남긴다**
3. `TOO_HOT` → `STEP_DOWN`, `TOO_COLD` → `STEP_UP`
4. 두 값짜리 CHECK 생성

NOTE **downgrade 는 지운 행을 되살리지 못한다.** 역 UPDATE 와 셋짜리 CHECK 복원까지만이고,
`PAUSE_AUTOMATION` 이었던 행은 돌아오지 않는다. 그 값을 고른 근거는 둘이다 — **운영 중인
매장이 없어 지킬 대상이 없고**, 그 값을 받을 창구가 이 릴리즈로 사라져 되살려도 다시 쓸 길이
없다. 그 행이 정말 필요해지는 날의 유일한 출처는 스키마 릴리즈 직전에 손으로 뜨는 덤프다.
되돌리려는 사람이 먼저 확인할 질의:
    select count(*) from comfort_feedback where feedback_type = 'PAUSE_AUTOMATION';
"""

import logging
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20260915_0001"
down_revision: Union[str, None] = "20260914_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


logger = logging.getLogger("alembic.runtime.migration")

_TABLE = "comfort_feedback"
_CONSTRAINT = "ck_comfort_feedback_feedback_type"

NEW_TYPES = "('STEP_DOWN', 'STEP_UP')"
OLD_TYPES = "('TOO_HOT', 'TOO_COLD', 'PAUSE_AUTOMATION')"

# 옛 값 → 새 값. downgrade 는 이 짝을 뒤집어 쓴다.
_RENAMES = (("TOO_HOT", "STEP_DOWN"), ("TOO_COLD", "STEP_UP"))


def upgrade() -> None:
    bind = op.get_bind()
    op.drop_constraint(_CONSTRAINT, _TABLE, type_="check")

    # 지운 수를 남기는 이유는 이 삭제가 되돌아오지 않기 때문이다. 배포 로그에 이 줄이
    # 있어야 나중에 "몇 건이 사라졌나" 를 덤프를 열지 않고 답할 수 있다.
    deleted = bind.execute(sa.text(f"delete from {_TABLE} where feedback_type = 'PAUSE_AUTOMATION'")).rowcount
    logger.info("%s 에서 feedback_type='PAUSE_AUTOMATION' 행 %s건을 지웠다", _TABLE, deleted)

    for old, new in _RENAMES:
        bind.execute(
            sa.text(f"update {_TABLE} set feedback_type = :new where feedback_type = :old"),
            {"old": old, "new": new},
        )
    op.create_check_constraint(_CONSTRAINT, _TABLE, f"feedback_type IN {NEW_TYPES}")


def downgrade() -> None:
    bind = op.get_bind()
    op.drop_constraint(_CONSTRAINT, _TABLE, type_="check")
    for old, new in _RENAMES:
        bind.execute(
            sa.text(f"update {_TABLE} set feedback_type = :old where feedback_type = :new"),
            {"old": old, "new": new},
        )
    op.create_check_constraint(_CONSTRAINT, _TABLE, f"feedback_type IN {OLD_TYPES}")
