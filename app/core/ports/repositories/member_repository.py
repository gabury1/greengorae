"""member 도메인(회원 생성·매장 초대·멤버십 생성) outbound 포트 계약."""

from datetime import datetime
from typing import Protocol, runtime_checkable
from uuid import UUID

from app.core.domain.models.auth.read_models import (
    AuthMember,
    AuthMembershipContext,
    OAuthProvider,
    StoreRole,
)


@runtime_checkable
class MemberRepository(Protocol):
    def find_or_create_member_by_oauth(
        self,
        oauth_provider: OAuthProvider,
        oauth_subject: str,
        email_normalized: str | None,
        name: str | None,
        resolved_name: str,
        can_claim: bool,
    ) -> AuthMember: ...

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
            회원이 active·미탈퇴가 아니면 AUTH_MEMBER_NOT_ALLOWED, 회원이 이미 다른
            매장에 활성 멤버십을 가졌으면 AUTH_MEMBER_ALREADY_HAS_STORE. 위 조건을
            모두 통과했는데도 처음 조회가 실패했던 경우엔 AUTH_INVITE_INVALID로
            떨어진다. 동시 요청 경합으로 멤버십 유일성 제약이 DB에서 뒤늦게
            깨지면(TOCTOU) 동일하게 AUTH_MEMBER_ALREADY_HAS_STORE.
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
        """Raises:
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
