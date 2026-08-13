"""members.status 에 'withdrawn' 을 허용한다 (상태 축 통합)

Revision ID: 20260728_0002
Revises: 20260728_0001
Create Date: 2026-07-28

`MemberStatus` 에 탈퇴가 없어서(active/suspended 뿐) 탈퇴를 `withdrawn_at` 필드로 우회
표현하고 있었다. 그 탓에 축이 둘로 갈려 "이 회원을 쓸 수 있나"를 물을 때마다 두 필드를
함께 봐야 했고, 더 나쁘게는 **정지가 `withdrawn_at` 을 함께 찍어** 정지와 탈퇴가 같은 값으로
저장됐다. 그러면 "탈퇴자 이메일은 재사용 허용"(`_ensure_email_available`)이 정지 회원에게도
걸려, 정지된 회원의 이메일을 남이 가져갈 수 있었다.

도메인 enum 은 이미 WITHDRAWN 을 상태로 승격했고 ORM CHECK 도 그 enum 에서 만든다
(`orm/member.py` 의 `_sql_values`). DB 제약만 옛 두 값에 머물러 있어, 엔티티가
`status='withdrawn'` 을 쓰려 하면 CheckViolation 으로 막힌다.

★ 데이터 이관은 하지 않는다
  기존 `withdrawn_at IS NOT NULL` 행을 'withdrawn' 으로 옮기고 싶겠지만, 그 값은 **정지가
  잘못 찍은 것**이라 탈퇴 이력이 아니다(20260728 배선 이전 동작). 옮기면 정지된 회원이
  탈퇴 회원으로 둔갑한다. 실제 탈퇴 경로는 아직 없어서(회원 스스로 탈퇴하는 엔드포인트가
  어디에도 없다) 진짜 탈퇴 행은 0건이다.

★ 적용 안전성
  허용 값을 **넓히는** 방향이라 기존 데이터가 무엇이든 upgrade 는 실패하지 않는다.
  downgrade 는 그 사이 'withdrawn' 행이 생겼다면 실패한다 — 되돌리려면 먼저 확인해야 한다:
    select count(*) from members where status = 'withdrawn';
"""

from alembic import op

revision = "20260728_0002"
down_revision = "20260728_0001"
branch_labels = None
depends_on = None

_CONSTRAINT = "ck_members_status"


def upgrade() -> None:
    op.drop_constraint(_CONSTRAINT, "members", type_="check")
    op.create_check_constraint(
        _CONSTRAINT,
        "members",
        "status IN ('active', 'suspended', 'withdrawn')",
    )


def downgrade() -> None:
    op.drop_constraint(_CONSTRAINT, "members", type_="check")
    op.create_check_constraint(
        _CONSTRAINT,
        "members",
        "status IN ('active', 'suspended')",
    )
