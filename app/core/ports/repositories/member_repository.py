"""member 도메인(회원 생성·매장 초대·멤버십 생성) outbound 포트 계약."""

from datetime import datetime
from typing import Protocol, runtime_checkable
from uuid import UUID

from app.core.domain.models.auth.read_models import AuthMembershipContext
from app.core.domain.models.member.enums.store_role import StoreRole
from app.core.domain.models.member.member import Member


@runtime_checkable
class MemberRepository(Protocol):
    def find_or_create_member_by_oauth(self, member: Member) -> Member:
        """소셜 신원(provider, subject)으로 회원을 찾고, 없으면 넘겨받은 엔티티를 저장한다.

        **엔티티를 받고 엔티티를 돌려준다.** 전에는 원시값 다섯 개를 받았는데, 그러려면 부르는
        쪽이 "이름이 없으면 기본값", "이메일은 정규화해서" 같은 회원 생성 규칙을 미리 적용해야
        했다 — 규칙이 응용 층과 저장소에 반씩 걸쳐 있었다. 이제 엔티티가 그 판정을 마친 상태로
        건너오고, 저장소는 찾고 저장하는 일만 한다.

        이미 아는 신원이면 **넘겨받은 엔티티는 버리고 저장된 회원을 돌려준다.** 그래서 호출측이
        만든 id·생성시각은 신규일 때만 쓰인다.
        """
        ...

    def use_invitation_to_create_membership(
        self,
        member_id: UUID,
        invite_code: str,
    ) -> AuthMembershipContext:
        """Raises:
        AppException: 초대코드가 어느 초대와도 매칭되지 않으면(잘못된 코드거나
            member_id 자체가 없으면) AuthErrorCode.AUTH_INVITE_INVALID. 매칭되는
            초대가 있어도 그 다음 조건을 순서대로 확인해 최초로 걸리는 것 하나만
            던진다 — 폐기됐으면 AUTH_INVITE_REVOKED, 이미 사용됐으면
            AUTH_INVITE_ALREADY_USED, 만료됐으면 AUTH_INVITE_EXPIRED, 초대가 속한
            매장이 운영 상태(ACTIVE/ONBOARDING)가 아니면 AUTH_STORE_NOT_ACTIVE,
            회원이 active·미탈퇴가 아니면 AUTH_MEMBER_NOT_ALLOWED. 위 조건을
            모두 통과했는데도 처음 조회가 실패했던 경우엔 AUTH_INVITE_INVALID로
            떨어진다. 회원이 **이 매장에** 이미 소속돼 있어 멤버십 유일성 제약
            (`uq_memberships_member_id_store_id`)이 INSERT 시점에 깨지면
            AUTH_MEMBER_ALREADY_HAS_STORE. 다른 매장 소속은 막지 않는다 —
            한 회원은 여러 매장에 동시에 active 일 수 있다(20260728_0001).
        """
        ...

    def create_store_invitation(
        self,
        store_id: UUID,
        connection_key: str,
        invite_role: StoreRole,
        expires_at: datetime,
        created_by_member_id: UUID | None,
    ) -> None:
        """`created_at` 은 **DB 시계**(`server_default now()`)다 — 어댑터가 일부러 안 넣는다.

        이 계약이 `create_store_invitation(invitation: StoreInvitation)` 로 바뀌어도
        그 컬럼만은 엔티티 값으로 옮기지 마라. `StoreInvitation.issue()` 가 이미
        `created_at=now`(앱 시계)를 채워 두므로 엔티티 필드를 그대로 옮겨 적기 쉬운데,
        아래 쿨다운이 `created_at > func.now() - 30s`(DB 시계)로 비교해서 앱-DB skew
        만큼 스로틀이 새거나 30초보다 오래 걸린다. 이유는 어댑터 INSERT 옆과
        `app/common/clock.py` 의 clock 주입 규약(§4·§6)에 있다.

        Raises:
        AppException: 대상 매장이 없으면 StoreErrorCode.STORE_NOT_FOUND. 매장이
            있어도 연결 가능한 운영 상태(ACTIVE/ONBOARDING)가 아니면
            MemberErrorCode.STORE_NOT_CONNECTABLE. 같은 매장의 owner용 연결 키를
            쿨다운(30초) 안에 다시 발급하려 하면 MemberErrorCode.INVITATION_RATE_LIMITED.
        """
        ...

    def revoke_active_store_invitation(
        self,
        store_id: UUID,
        invite_role: StoreRole,
    ) -> int:
        """Raises:
        AppException: 대상 매장이 없으면 StoreErrorCode.STORE_NOT_FOUND(매장
            상태는 가리지 않는다 — 비활성 매장에 남은 초대도 폐기는 허용).
        """
        ...
