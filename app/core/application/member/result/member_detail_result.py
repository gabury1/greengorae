"""application · Result — 회원 한 명의 **상세**가 채널로 나가는 모양.

돌려주는 usecase 넷: 단건 조회 · 수정 · 정지 · 목록(항목으로).
"""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.core.application.membership.result.membership_result import MembershipResult
from app.core.domain.models.member.member import Member, MemberStatus
from app.core.ports.contracts.membership import MembershipView


class MemberDetailResult(BaseModel):
    # 응답 본문 그 자체다 — 라우터가 이 타입을 `response_model` 로 선언하고 통과시킨다.
    model_config = ConfigDict(frozen=True)

    """회원 한 명의 상세가 응용을 떠나 채널로 나가는 모양.

    이름의 `Detail` 은 짝이 되는 `MemberListResult`(한 페이지)와 가르는 말이다 —
    목록도 이 모양을 항목으로 싣지만, 무엇 하나를 답하는지가 다르다.

    **회원을 화면 모양으로 옮기는 경로가 넷이다** — 목록·단건 조회와 쓰기 응답 둘
    (PATCH·DELETE `/users/{id}`). 넷이 각자 필드를 나열하면 필드가 하나 늘 때 한 곳만
    고치는 사고가 난다. 그래서 조립을 `of` 하나로 모으고, 그 자리를 **결과 타입 자신**이
    갖는다(2026-08-04 전에는 `ports.contracts.member.dashboard_member_of` 라는 모듈 함수였다 —
    결과를 만드는 일이 결과 밖에 있었고, 계약 층에 있어 응용이 자기 출력을 소유하지 못했다).

    엔티티를 그대로 싣지 않는다 — 필요한 것만 골라 옮긴다(Entity 부품 §6).
    """

    id: UUID  # 회원 uuid7
    email: str | None  # 정규화된 표기. 소셜 provider 가 안 주면 None
    name: str  # 표시 이름. 비어 있을 수 없다(없으면 "사용자")
    phone: str | None  # 숫자만 남긴 표기. 미등록이면 None
    oauth_provider: str | None  # "google" · "kakao" 등 로그인 수단
    is_platform_admin: bool  # 대시보드 관리자인가
    status: MemberStatus  # 세 값 전부 담길 수 있다 — 정본 R 은 저장된 행을 상태와 무관하게 되살린다
    withdrawn_at: datetime | None  # 탈퇴 시각. 탈퇴 안 했으면 None
    created_at: datetime  # 가입 시각
    updated_at: datetime  # 마지막 수정 시각(전이가 없으면 안 움직인다)
    memberships: list[MembershipResult]  # 매장을 조인한 소속. 없으면 빈 리스트

    @classmethod
    def of(cls, member: Member, memberships: list[MembershipView]) -> "MemberDetailResult":
        """엔티티 + 이미 조회된 소속 투영 → 결과.

        소속은 **인자로 받는다.** 여기는 DB 를 모른다 — 소속 목록은 조회 포트
        (`MembershipQueries.list_memberships`)가 매장을 조인해 만들고, 그 View 를 여기서
        결과로 옮긴다(저장소가 만든 모양을 채널로 그대로 흘리지 않는다).

        값객체는 표기 한 벌로 풀어서 넣는다. 전에는 행 값을 그대로 실어 저장된 전화번호가
        `010-1234-5678` 과 `01012345678` 로 갈린 채 나갔고, 목록 검색이 그걸 못 찾았다.
        """
        return cls(
            id=member.id,
            email=member.email.value if member.email else None,
            name=member.name,
            phone=member.phone.value if member.phone else None,
            oauth_provider=member.oauth_provider.value,
            is_platform_admin=member.is_platform_admin,
            status=member.status,
            withdrawn_at=member.withdrawn_at,
            created_at=member.created_at,
            updated_at=member.updated_at,
            memberships=[MembershipResult.of(view) for view in memberships],
        )
