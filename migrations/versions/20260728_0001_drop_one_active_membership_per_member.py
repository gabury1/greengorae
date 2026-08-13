"""drop uq_memberships_active_member_one_store ("한 회원 = 활성 매장 1곳" 제약 철거)

Revision ID: 20260728_0001
Revises: 20260727_0003
Create Date: 2026-07-28

이 부분 UNIQUE 인덱스는 `status='active'` 인 행에 한해 `member_id` 를 유일하게 만들어,
**한 회원이 동시에 두 매장에 소속될 수 없게** 막아왔다(MVP 최초 스키마 20260606_0001 부터).

★ 왜 버리나
  다점포 점주·겸직은 정상 운영이다. 한 사람이 본점과 분점을 함께 보거나, 매니저가 두 매장을
  겸하는 건 막을 이유가 없는 실제 업무다. 이 제약은 요구사항에서 나온 게 아니라 MVP 스키마에
  얹힌 뒤 아무도 되묻지 않은 채 굳었다.

  같은 날(2026-07-09) 나온 `20260709_0002_allow_multiple_store_owners` 가 "매장당 owner 1명"
  인덱스를 **걷어냈다는 점**이 방증이다 — 한쪽은 매장에 여러 owner 를 허용하면서, 다른 쪽은
  회원에게 매장 하나만 허용하고 있었다. 두 규칙의 방향이 반대였다.

★ 같은 규칙이 8곳에 흩어져 있었다 (이번에 함께 걷음)
  1. 이 인덱스 (DB 강제 — 실질 정본)
  2. `orm/member.py` MembershipRow.__table_args__ 미러링
  3. `postgres_member_repository._MEMBERSHIP_UNIQUENESS_CONSTRAINTS` (IntegrityError → 409 번역)
  4. `domain/services/member_service.ensure_no_active_membership` (초대 수락 경로)
  5. `domain/services/member/membership_rules_service.ensure_no_other_active_membership` (대시보드 경로)
  6. `persistence/membership_helpers.ensure_no_active_membership_in_other_store` (선조회 SQL)
  7. 포트 계약 문서 3곳 (`ports/repositories/admin_repository.py`)
  8. 에러코드 2개 — 같은 규칙인데 경로마다 달랐다:
     `AuthErrorCode.AUTH_MEMBER_ALREADY_HAS_STORE` / `MemberErrorCode.DASHBOARD_MEMBER_ALREADY_ACTIVE_IN_STORE`

★ 남는 제약
  `uq_memberships_member_id_store_id` — **같은 (회원, 매장) 쌍의 중복 행**은 계속 막는다.
  버리는 건 "여러 매장에 동시 소속"뿐이고, 한 매장에 같은 회원이 두 줄 생기는 사고는 그대로 차단된다.

★ 적용 안전성
  제약 **완화** 방향이라 기존 데이터가 무엇이든 upgrade 는 실패하지 않는다.
  반대로 downgrade 는 그 사이 한 회원이 두 매장에 active 로 붙었다면 인덱스 생성이 실패한다 —
  되돌리려면 위반 행을 먼저 정리해야 한다(아래 주석 참조).
"""

from alembic import op
import sqlalchemy as sa

revision = "20260728_0001"
down_revision = "20260727_0003"
branch_labels = None
depends_on = None

_INDEX_NAME = "uq_memberships_active_member_one_store"


def upgrade() -> None:
    op.drop_index(_INDEX_NAME, table_name="memberships")


def downgrade() -> None:
    # 되돌리기 전 위반 행 확인이 필요하다. 한 회원이 두 매장에 active 로 남아 있으면
    # 이 create_index 가 UniqueViolation 으로 실패한다:
    #   select member_id, count(*) from memberships where status = 'active'
    #   group by member_id having count(*) > 1;
    op.create_index(
        _INDEX_NAME,
        "memberships",
        ["member_id"],
        unique=True,
        postgresql_where=sa.text("status = 'active'"),
    )
