"""members.oauth_provider 에서 'naver' 를 뺀다 (구현 없는 값 정리)

Revision ID: 20260728_0003
Revises: 20260728_0002
Create Date: 2026-07-28

CHECK 는 네 값을 허용해 왔는데 실제 검증기는 셋뿐이다 — `oauth_social_provider_verifier` 가
google·apple·kakao 만 분기하고, 그 외는 `AuthErrorCode.AUTH_PROVIDER_UNSUPPORTED` 로 떨어진다.
즉 **DB 는 받아주는데 앱이 거부하는 값**이 하나 있었다.

그 어긋남이 밖으로도 번져 있었다. 도메인 enum·DB CHECK 는 naver 를 알고, 포트 계약과 요청·응답
DTO 의 `Literal[...]` 셋은 몰랐다. 목록을 네 곳에 손으로 베껴 두었으니 갈릴 수밖에 없었다.
이번에 셋을 도메인 enum 참조로 바꿔 정의를 하나로 모았고, 그 enum 에서 naver 를 뺐다.
ORM CHECK 는 enum 에서 파생되므로(`orm/member.py` 의 `_sql_values`) 스키마만 따라오면 된다.

★ 적용 안전성
  허용 값을 **좁히는** 방향이라, 기존 행에 'naver' 가 있으면 실패한다. naver 로 가입할 경로가
  애초에 없어(검증기 부재) 그런 행은 없을 것으로 보지만, 운영 반영 전 확인한다:

    select count(*) from members where oauth_provider = 'naver';

  downgrade 는 넓히는 방향이라 언제나 안전하다.
"""

from alembic import op

revision = "20260728_0003"
down_revision = "20260728_0002"
branch_labels = None
depends_on = None

_CONSTRAINT = "ck_members_oauth_provider"


def upgrade() -> None:
    op.drop_constraint(_CONSTRAINT, "members", type_="check")
    op.create_check_constraint(
        _CONSTRAINT,
        "members",
        "oauth_provider IN ('kakao', 'google', 'apple')",
    )


def downgrade() -> None:
    op.drop_constraint(_CONSTRAINT, "members", type_="check")
    op.create_check_constraint(
        _CONSTRAINT,
        "members",
        "oauth_provider IN ('kakao', 'naver', 'google', 'apple')",
    )
