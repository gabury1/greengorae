"""domain · Entity — 소속.

회원이 **어느 매장에서 무슨 역할인지**를 추적한다. 회원과 매장을 잇는 관계 엔티티이고,
식별자로 추적되므로 역할이나 상태가 바뀌어도 같은 소속으로 남는다. 이 타입은 자기 한 행으로
판정되는 것만 진다 — 살아 있는가, 어떤 역할인가, 어디로 전이할 수 있는가.

- 상태는 **오간다**: 활성 ⇄ 보관. 보관은 물리 삭제가 아니라 전이이고 되돌릴 수 있다
  (매장의 `ARCHIVED` 가 종착역인 것과 다르다).
- 역할에는 **위계가 없다.** 승격·강등을 방향으로 가르지 않는다 — 가르면 두 경로의 권한 검사가
  갈린다. 어느 역할로든 바꿀 수 있고, 막는 것은 "같은 역할로 바꾸기"뿐이다.
- 한 회원이 **여러 매장에 동시에 활성**일 수 있다(다점포 점주·겸직). 매장별 중복만
  `uq_memberships_member_id_store_id` 가 막는다.
- ⚠️ **여러 행에 걸친 규칙은 여기서 지지 않는다.** "매장에 owner 가 하나는 남아야 한다"는
  다른 소속들을 세어야 알고, "회원·매장이 연결 가능한가"는 두 엔티티에 걸친다 — 둘 다
  `domain/services/member/membership_rules_service.py` 가 진다.
- ⚠️ **"누가 이 소속을 고쳐도 되나"도 여기서 지지 않는다.** 어겨도 데이터는 모순되지 않고
  사람만 곤란해지는 규칙이라 인가 층 몫이다(자기 자신을 대상으로 하는 것은
  `common/authorization.forbid_self_target`).
- ⚠️ 저장 매핑(`MembershipRow`)과 짝이다. 두 어휘는 각각 `ck_memberships_store_role` ·
  `ck_memberships_status` CheckConstraint 와 같은 목록을 들고 있다.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from uuid6 import uuid7

from app.common.error import AppException, MemberErrorCode
from app.core.domain.models.member.enums.membership_status import MembershipStatus
from app.core.domain.models.member.enums.store_role import StoreRole


class Membership(BaseModel):
    # 둘 다 pydantic 기본이 off다. 끄면 기본값과 대입이 검증을 건너뛴다.
    model_config = ConfigDict(validate_default=True, validate_assignment=True)

    id: UUID
    # member_id + store_id: 회원과 매장을 잇는 다대다 조인 엔티티의 양쪽 외래키.
    member_id: UUID
    store_id: UUID
    store_role: StoreRole
    status: MembershipStatus = MembershipStatus.ACTIVE
    created_at: datetime
    updated_at: datetime

    @classmethod
    def grant(
        cls,
        *,
        member_id: UUID,
        store_id: UUID,
        role: StoreRole,
        now: datetime,
    ) -> Membership:
        """회원에게 매장 소속을 부여한다.

        부여 가능 여부(회원이 쓸 수 있는 상태인가, 매장이 연결 가능한가)는 여기서 판정하지
        않는다 — 두 엔티티에 걸친 판정이라 도메인 서비스가 이미 걸렀다는 전제다.

        식별자는 여기서 만든다 — 내부 PK 라 밖에서 정해 줄 이유가 없고, 인자로 받으면
        엉뚱한 id(예: `member_id`)를 넣는 사고를 타입이 막지 못한다.

        Args:
            member_id: 소속될 회원.
            store_id: 소속될 매장.
            role: 부여할 역할.
            now: 부여 시각.
        Returns:
            활성 상태의 새 소속.
        """
        return cls(
            id=uuid7(),
            member_id=member_id,
            store_id=store_id,
            store_role=role,
            status=MembershipStatus.ACTIVE,
            created_at=now,
            updated_at=now,
        )

    def is_active(self) -> bool:
        """이 소속이 살아 있는가.

        Returns:
            활성이면 True. 세션 발급·권한 판정이 이 값을 전제한다.
        """
        return self.status is MembershipStatus.ACTIVE

    def has_role(self, role: StoreRole) -> bool:
        """이 소속의 역할이 주어진 역할과 같은가.

        위계를 보지 않는다 — "이상/이하"가 아니라 같은지만 본다.

        Args:
            role: 대조할 역할.
        Returns:
            같으면 True.
        """
        return self.store_role is role

    def archive(self, *, now: datetime) -> None:
        """소속을 보관한다. 되돌릴 수 있다(`reactivate`).

        물리 삭제가 아니라 상태 전이다 — 소속 이력을 남겨야 하고, 재활성 경로가 그 행을
        다시 쓴다.

        Args:
            now: 전이 시각.
        Raises:
            AppException: 이미 보관됐으면 MemberErrorCode.DASHBOARD_MEMBERSHIP_CONFLICT.
                같은 상태로 다시 가는 것은 전이가 아니다.
        """
        if self.status is MembershipStatus.ARCHIVED:
            raise AppException(MemberErrorCode.DASHBOARD_MEMBERSHIP_CONFLICT)
        self.status = MembershipStatus.ARCHIVED
        self.updated_at = now

    def reactivate(self, *, now: datetime) -> None:
        """보관된 소속을 되살린다.

        회원·매장이 지금도 연결 가능한지는 여기서 보지 않는다 — 두 엔티티에 걸친 판정이라
        도메인 서비스가 이 전이 앞에서 건다.

        Args:
            now: 전이 시각.
        Raises:
            AppException: 이미 활성이면 MemberErrorCode.DASHBOARD_MEMBERSHIP_CONFLICT.
        """
        if self.status is MembershipStatus.ACTIVE:
            raise AppException(MemberErrorCode.DASHBOARD_MEMBERSHIP_CONFLICT)
        self.status = MembershipStatus.ACTIVE
        self.updated_at = now

    def change_role(self, role: StoreRole, *, now: datetime) -> None:
        """역할을 바꾼다.

        승격·강등을 가리지 않는다 — 역할에 위계가 없고, 방향으로 허용을 갈랐다면 두 경로의
        권한 검사가 갈렸을 것이다. 이 변경이 매장의 마지막 owner 를 없애는지는 다른 소속을
        세어야 알므로 도메인 서비스가 앞에서 판정한다.

        Args:
            role: 바꿀 역할.
            now: 전이 시각.
        Raises:
            AppException: 보관된 소속이거나 이미 그 역할이면
                MemberErrorCode.DASHBOARD_MEMBERSHIP_CONFLICT. 살아 있지 않은 소속의 역할을
                고치는 것은 뜻이 없고, 같은 역할로 바꾸는 것은 변경이 아니다.
        """
        if not self.is_active() or self.has_role(role):
            raise AppException(MemberErrorCode.DASHBOARD_MEMBERSHIP_CONFLICT)
        self.store_role = role
        self.updated_at = now
