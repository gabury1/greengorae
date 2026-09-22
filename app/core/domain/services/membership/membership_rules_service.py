"""domain · Service — 회원↔매장 소속의 "연결 가능·마지막 owner" 판정."""

from app.common.error import AppException, MemberErrorCode, MembershipErrorCode


class MembershipRulesService:
    """소속의 "마지막 owner"·"연결 가능" 판정을 진다 — 조회는 호출자가 이미 마쳤다."""

    def ensure_not_last_owner(self, *, has_no_remaining_active_owner: bool) -> None:
        """이 전이가 매장에 owner를 0명으로 만드는지 판정한다.

        "마지막 owner 인가"는 실제로는 그 회원(또는 멤버십) 외에 살아있는 active owner가 하나도
        없는 매장이 있는지를 세어야 아는 사실이라, 그 조회는 호출자(membership_helpers의 SQL)가
        이미 마쳤다는 전제로 결과만 받는다.

        Args:
            has_no_remaining_active_owner: 이 전이를 적용하면 매장에 active owner가 하나도
                남지 않는지(그 매장이 존재한다는 뜻으로 이미 조회됐는지) 여부.
        Raises:
            AppException: `has_no_remaining_active_owner`가 참이면
                MembershipErrorCode.LAST_OWNER_FORBIDDEN(409)으로 던진다.
        """
        if has_no_remaining_active_owner:
            raise AppException(MembershipErrorCode.LAST_OWNER_FORBIDDEN)

    def ensure_member_connectable(self, *, member_connectable: bool) -> None:
        """소속 부여/재활성화의 회원 쪽 선행조건 — active & 미탈퇴여야 한다.

        매장 쪽 판정(호출부가 `StoreStatus.is_connectable` 에 직접 묻는다)과 나눠 둔 이유: 원래
        SQL 헬퍼가 회원이 이 조건을 못 만족하면 매장 행을 조회(및 잠금)하지 않고 바로 실패했다
        (불필요한 `FOR UPDATE` 회피) — 두 판정을 하나로 합치면 호출자가 그 짧은 회로를 못
        재현하고 매번 매장까지 조회하게 된다.

        Args:
            member_connectable: 회원이 존재하고 status가 active이며 withdrawn_at이 없는지(조회 결과).
        Raises:
            AppException: 참이 아니면 MemberErrorCode.MEMBER_NOT_FOUND(404)로 던진다.
        """
        if not member_connectable:
            raise AppException(MemberErrorCode.MEMBER_NOT_FOUND)
