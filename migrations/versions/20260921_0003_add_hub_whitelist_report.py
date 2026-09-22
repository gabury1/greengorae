"""hubs 에 화이트리스트 보고 칸을 낸다 — 허브가 마지막으로 알려 온 상태의 원문 스냅샷

Revision ID: 20260921_0003
Revises: 20260921_0002
Create Date: 2026-09-21

**왜.** 새 펌웨어(PR #19)의 허브는 BLE 화이트리스트에 있는 노드만 받는다. 서버는 그 목록을
저장하지 않고 `nodes.hub_id` 로 매번 계산한다(정본 문서 §3 D1) — 그래서 새 테이블도, 허브당
상태 한 줄도 없다. 다만 허브가 스스로 뭐라고 하는지(`phase`·`capacity`·`applied_addresses`
등)를 사람이 볼 자리는 필요하다 — 그게 이 판이 여는 칸 둘이다.

**저장하는 것은 원문이지 정본이 아니다.** `whitelist_report` 는 허브가 보낸 `whitelist`
객체를 그대로 덮어쓰는 관측 스냅샷이다(정본 문서 §3 D3). 서버가 판정에 참조하는 진실은
여전히 `nodes.hub_id` 뿐이고, 이 칸은 "지금 허브가 뭐라고 하는지"를 보여줄 뿐이다.

**CHECK 은 object 인지만 잰다.** 허브가 보내는 표의 필드(`phase` 8개·`capacity`·
`error_stage` 등)를 강한 스키마로 재지 않는다(§3 D3) — 모르는 phase 하나 때문에 관측
전체를 저장에서 거부하면, 그 관측이야말로 사람이 봐야 할 신호(현장에서 뭔가 안 맞는다)를
잃는다. 도메인이 특정 필드를 읽어야 할 때만 `HubWhitelistReport` VO 로 그 자리에서 느슨하게
복원한다(읽기용 렌즈이지 저장 스키마가 아니다).

**둘 다 nullable, 백필 없음.** 기존 허브는 첫 보고 때 채워진다. `Hub` 도메인 엔티티에도
`HubRow` ORM 선언에도 이 두 칼럼을 싣지 않는다 — `HubRepository.record_whitelist_report`/
`get_whitelist_report` 가 `HubRow.__table__` 대신 가벼운 Core `table()` 표현
(`postgres_hub_repository.py` 의 `_hubs_whitelist_columns`)으로 직접 읽고 쓴다.
`test_orm_conventions.py` 의 "저장 컬럼 ↔ 엔티티 필드 1:1" 래칫은 `HubRow.__table__` 과
엔티티를 대조할 뿐이라, 그쪽에 없는 이 두 칼럼은 애초에 그 래칫의 대상이 아니다.

**적용 안전성.** 둘 다 nullable 이고 `server_default` 가 없다 — 기존 행 전부가 `NULL`
그대로 남는다. `ADD COLUMN` 두 개와 CHECK 하나뿐이라 데이터 이관이 없다.

로컬 `tempio-postgres`(PostgreSQL 17)에 실제로 걸어 확인했다: 기존 허브 행이 그대로
남고(`NULL`/`NULL`), object 가 아닌 값(배열·문자열·숫자)은 거절되며 object 는 통과한다.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "20260921_0003"
down_revision: Union[str, None] = "20260921_0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_TABLE = "hubs"
_REPORT_COLUMN = "whitelist_report"
_OBSERVED_AT_COLUMN = "whitelist_reported_at"
_SHAPE_CONSTRAINT = "ck_hubs_whitelist_report_is_object"


def upgrade() -> None:
    op.add_column(_TABLE, sa.Column(_REPORT_COLUMN, JSONB(none_as_null=True), nullable=True))
    op.add_column(
        _TABLE,
        sa.Column(_OBSERVED_AT_COLUMN, sa.DateTime(timezone=True), nullable=True),
    )
    op.create_check_constraint(
        _SHAPE_CONSTRAINT,
        _TABLE,
        f"{_REPORT_COLUMN} IS NULL OR jsonb_typeof({_REPORT_COLUMN}) = 'object'",
    )


def downgrade() -> None:
    op.drop_constraint(_SHAPE_CONSTRAINT, _TABLE, type_="check")
    op.drop_column(_TABLE, _OBSERVED_AT_COLUMN)
    op.drop_column(_TABLE, _REPORT_COLUMN)
