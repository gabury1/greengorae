"""member 어댑터 두 갈래가 함께 쓰는 회원 projection 컬럼 목록과 행→투영 매퍼.

원래 `postgres_admin_member_repository.py`(2026-08-01 에 `postgres_member_repository.py`
로 합쳐지며 사라진 파일)의 모듈 상수(`_USER_COLUMNS`)와 저장소
메서드(`PostgresAdminMemberRepository._member_from_row`)였다. 조회 구현
(`postgres_admin_queries.py`)이 정본 저장소에서 파일 단위로 갈라지면서 서로를 import 할
수 없게 됐다 — import-linter 독립성 계약이 파일 단위라, 한쪽이 다른 쪽의 private 헬퍼를
부르면 그 계약이 무의미해진다. 그래서 두 헬퍼를 여기로 끌어올린다 —
`row_converters.py`·`membership_helpers.py`·`device_row_converters.py`
·`auth_membership_context.py`와 같은 선례다. `postgres_` 접두사가 없는 파일이라
래칫·독립성 계약 어디에도 걸리지 않는다.

**컬럼 목록과 매퍼를 같은 파일에 둔 이유는 원래 주석이 이미 적어 뒀다** — 둘이 갈리면
SELECT 한 컬럼과 매핑이 어긋난다. 갈라진 두 어댑터에 각각 사본을 두면 정확히 그 사고가
난다(한쪽만 컬럼을 추가하는 식). 그래서 한 벌로 여기 함께 둔다.

쓰는 쪽은 오늘 조회 구현(`postgres_admin_queries.py`: `list_members`) **하나뿐**이다 —
정본 저장소 쪽 소비자(`_fetch_member`·`_member_from_row_with_session`)는 2026-08-01
Member 전환에서 사라졌다(정본 R/U 가 투영이 아니라 엔티티를 돌려주게 됐다). 이 파일을
지우지 않고 둔 이유는 `_USER_COLUMNS` 와 매퍼가 여전히 한 벌이어야 하기 때문이고,
"두 갈래가 공유한다"는 전제는 지금 **한 갈래로 줄었다**는 사실을 여기 적어 둔다.

SQL·주석은 옮기기 전 그대로다(질의 표현·판정 이력 보존). `_member_from_row`는 저장소
인스턴스 상태를 하나도 보지 않았으므로 `self` 만 떼고 모듈 함수가 됐다.
"""

from app.core.adapters.outbound.persistence.orm.member import MemberRow
from app.core.domain.models.member.member import Member
from app.core.ports.contracts.member import (
    DashboardMember,
    DashboardMembership,
    dashboard_member_of,
)

# _fetch_member·list_users가 공유하는 회원 projection 컬럼 목록(SELECT 목록과 매퍼가 갈리지
# 않도록 한곳에서 정의). 순서·키는 옛 raw SQL과 1:1, `.mappings()` 키는 컬럼명 그대로다.
_USER_COLUMNS = (
    MemberRow.id,
    MemberRow.email,
    MemberRow.name,
    MemberRow.phone,
    MemberRow.oauth_provider,
    MemberRow.oauth_subject,
    MemberRow.is_platform_admin,
    MemberRow.status,
    MemberRow.withdrawn_at,
    MemberRow.created_at,
    MemberRow.updated_at,
)


def _member_from_row(
    row,
    memberships: list[DashboardMembership],
) -> DashboardMember:
    """행을 엔티티로 세운 뒤 응답 투영으로 옮겨 담는다.

    읽기도 도메인을 거치는 이유는 값 규칙이 응답에 걸리게 하기 위해서다. 전에는 행 값을
    그대로 실어, 저장된 전화번호가 `010-1234-5678` 과 `01012345678` 로 갈린 채 나가고
    목록 검색이 그걸 못 찾았다. 이제 `Phone`·`Email` 값객체가 표기를 한 벌로 모으고,
    "pending 계정인가" 같은 판정도 엔티티 메서드가 답한다(문자열 접두어 비교를 재구현하지 않는다).

    엔티티를 그대로 응답에 싣지는 않는다 — 필요한 것만 골라 옮긴다(Entity 부품 §6).

    **필드를 고르는 일 자체는 여기가 아니라 계약이 진다**(`ports.contracts.member.
    dashboard_member_of`). 쓰기 응답 경로(usecase)도 같은 함수를 쓰므로, 필드가 하나 늘 때
    고칠 자리가 하나다. 여기 남은 것은 "행에서 엔티티를 세운다"뿐이다.
    """
    member = Member.model_validate(row, from_attributes=True)
    return dashboard_member_of(member, memberships)
