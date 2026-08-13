"""application · Result — 소속 한 건이 채널로 나가는 모양.

돌려주는 usecase 다섯: 목록 · 부여 · 수정 · 보관 · 소유이전. 회원 결과(`MemberDetailResult`)도
이것을 항목으로 품는다.
"""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.core.domain.models.member.enums.membership_status import MembershipStatus
from app.core.domain.models.member.enums.store_role import StoreRole
from app.core.ports.contracts.membership import MembershipView


class MembershipResult(BaseModel):
    """소속 한 건이 응용을 떠나 채널로 나가는 모양."""

    # 응답 본문 그 자체다 — 라우터가 이 타입을 `response_model` 로 선언하고 통과시킨다.
    model_config = ConfigDict(frozen=True)

    id: UUID  # 소속 uuid7
    member_id: UUID  # 소속된 회원
    store_id: UUID  # 소속된 매장
    store_name: str  # 조인해 실은 매장 이름 — 엔티티에는 없다
    store_status: str  # 조인해 실은 매장 상태
    store_role: StoreRole  # owner · manager · staff · viewer
    status: MembershipStatus  # active · archived(보관 — 되돌릴 수 있다)
    created_at: datetime  # 소속이 생긴 시각
    updated_at: datetime  # 마지막 전이 시각

    @classmethod
    def of(cls, view: MembershipView) -> "MembershipResult":
        """저장소가 준 View 를 채널로 나갈 모양으로 옮긴다.

        지금은 필드가 1:1 이다. **그래도 갈라 두는 이유**는 방향이 다르기 때문이다 — View 가
        바뀌는 사유(저장·조인)와 이 결과가 바뀌는 사유(화면이 무엇을 필요로 하나)가 같지 않다.
        """
        return cls(
            id=view.id,
            member_id=view.member_id,
            store_id=view.store_id,
            store_name=view.store_name,
            store_status=view.store_status,
            store_role=view.store_role,
            status=view.status,
            created_at=view.created_at,
            updated_at=view.updated_at,
        )
