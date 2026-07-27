"""매장 연결 키(초대) 발급·소비가 강제하는, 한 엔티티에 담기지 않는 member 판정.

목적: postgres_member_repository가 쥐고 있던 업무 판정(연결 키 발급/폐기 대상 매장의
      존재·상태, 초대코드 사용 실패의 정확한 원인)을 저장소에서 걷어내 여기로 옮긴다.
      두 판정 모두 "엔티티를 세울지 정하는 게이트"(StoreInvitation을 만들기 전 매장
      상태 확인)이거나 "여러 엔티티(초대·매장·회원·멤버십)에 걸친 진단"이라 Member·
      Membership 엔티티 한쪽에 담기지 않는다.
핵심 책임:
- ensure_store_invitable: 연결 키 발급 대상 매장의 존재·상태 판정.
- ensure_store_exists: 연결 키 폐기 대상 매장의 존재 판정.
- ensure_invitation_not_revoked/not_used/not_expired/store_active/member_allowed,
  ensure_no_active_membership: 초대코드 사용 실패 원인 진단을 이루는 개별 판정.
  하나로 합치지 않고 조건별로 쪼갠 이유는, 저장소가 각 판정 사이에서 "다음 판정에
  필요한 조회를 할지 말지"를 원래대로 지연 평가해야 하기 때문이다(아래 마지막
  조건인 활성 멤버십 조회는 그 앞 조건이 전부 통과했을 때만 실행된다 — 항상 다
  조회한 뒤 판정하면 불필요한 조회가 추가돼 원래 동작보다 느려진다).
부작용: 없음 — 전부 판정 결과로 AppException을 던지거나 조용히 반환할 뿐, 아무것도
      바꾸지 않는다.
주요 협력자: 포트 없음. 원자성(행 잠금)은 호출측인 저장소가 자신의 트랜잭션으로 이미
      지키고 있고, 여기는 그 트랜잭션 안에서 이미 읽은 원시값을 받아 판정만 내린다
      (도메인이 ORM Row를 몰라도 되게, 값 추출은 저장소가 하고 여기엔 원시값만 온다).

주의: PostgresRepository 부품 규율은 통상 "규칙은 usecase가 이미 걸고 저장소는
      호출하지 않는다"이지만, 이 판정들은 행 잠금(FOR UPDATE)을 쥔 채로 같은
      트랜잭션 안에서 확정돼야 하는 원자적 판정이라 usecase로 미리 뺄 수 없다
      (미리 빼면 잠금 밖에서 검사하는 셈이 돼 TOCTOU 경합이 되살아난다). D15의
      "원자성이 필요한 작업이면 무상태여도 도메인 서비스" 예외에 해당해, 저장소가
      이 무상태 함수를 트랜잭션 내부에서 호출하는 형태로 둔다(같은 패턴이
      postgres_device_repository.py → OfflineStatusService에도 이미 있다).
"""

from datetime import datetime

from app.common.error import AppException, AuthErrorCode, MemberErrorCode, StoreErrorCode

# 연결 키 발급/소비가 허용되는 매장 상태 — 매장이 폐업(ARCHIVED)·중단(INACTIVE)이면
# 새 연결 키를 내주거나 그 매장으로 합류시키지 않는다(업무 정책 상수).
_CONNECTABLE_STORE_STATUSES = ("ACTIVE", "ONBOARDING")


def is_connectable_store_status(store_status: str) -> bool:
    """매장이 신규/재활성 소속을 받아도 되는 운영 상태(ACTIVE/ONBOARDING)인지만 판정한다.

    매장 존재 여부는 여기서 판정하지 않는다(호출자가 이미 조회해 status 문자열을 쥐고
    있다는 전제) — 이 파일 안의 `ensure_store_invitable`·`ensure_invitation_store_active`뿐
    아니라 `app.core.domain.services.member.membership_rules_service.ensure_store_connectable`
    (대시보드의 소속 생성/재활성 판정)도 이 함수를 그대로 가져다 쓴다. 같은 조건을 두 파일에
    따로 베껴두면 한쪽만 고치는 사고(정책 변경 시 드리프트)가 나므로 조건은 여기 하나로
    모으되, 실패 시 던지는 코드는 호출자별로 다르다(대시보드 소속 생성/재활성은
    DashboardErrorCode.DASHBOARD_MEMBERSHIP_CONFLICT, 초대 발급은
    MemberErrorCode.STORE_NOT_CONNECTABLE, 초대 소비는 AuthErrorCode.AUTH_STORE_NOT_ACTIVE
    — 세 코드는 서로 다른 API 계약이라 하나로 합치면 그 중 하나의 응답이 바뀐다). 그래서 이
    함수는 bool만 돌려주고, 코드를 실어 던지는 건 각 호출자 몫으로 남긴다.

    Args:
        store_status: 매장의 현재 상태(매장이 존재한다는 전제로 이미 조회된 값).
    Returns:
        ACTIVE/ONBOARDING이면 True.
    """
    return store_status in _CONNECTABLE_STORE_STATUSES


def ensure_store_invitable(store_status: str | None) -> None:
    """연결 키 발급 대상 매장이 존재하고, 발급 가능한 상태인지 판정한다.

    Args:
        store_status: 대상 매장의 현재 상태. 매장 행 자체가 없으면 None.
    Raises:
        AppException: 매장이 없으면 StoreErrorCode.STORE_NOT_FOUND. 있어도
            ACTIVE/ONBOARDING이 아니면 MemberErrorCode.STORE_NOT_CONNECTABLE.
    """
    if store_status is None:
        raise AppException(StoreErrorCode.STORE_NOT_FOUND)
    if not is_connectable_store_status(store_status):
        raise AppException(MemberErrorCode.STORE_NOT_CONNECTABLE)


def ensure_store_exists(store_found: bool) -> None:
    """연결 키 폐기 대상 매장이 존재하는지만 판정한다.

    발급(ensure_store_invitable)과 달리 폐기는 매장 상태를 가리지 않는다 —
    비활성화된 매장에 남은 초대도 폐기는 허용해야 하기 때문이다.

    Args:
        store_found: 대상 store_id로 매장 행을 찾았는지 여부.
    Raises:
        AppException: 못 찾았으면 StoreErrorCode.STORE_NOT_FOUND.
    """
    if not store_found:
        raise AppException(StoreErrorCode.STORE_NOT_FOUND)


def ensure_invitation_not_revoked(revoked_at: datetime | None) -> None:
    """초대가 폐기되지 않았는지 판정한다.

    Args:
        revoked_at: 초대가 폐기된 시각. 없으면 None.
    Raises:
        AppException: 폐기됐으면 AuthErrorCode.AUTH_INVITE_REVOKED.
    """
    if revoked_at is not None:
        raise AppException(AuthErrorCode.AUTH_INVITE_REVOKED)


def ensure_invitation_not_used(used_at: datetime | None) -> None:
    """초대가 이미 사용되지 않았는지 판정한다.

    Args:
        used_at: 초대가 이미 사용된 시각. 없으면 None.
    Raises:
        AppException: 이미 사용됐으면 AuthErrorCode.AUTH_INVITE_ALREADY_USED.
    """
    if used_at is not None:
        raise AppException(AuthErrorCode.AUTH_INVITE_ALREADY_USED)


def ensure_invitation_not_expired(expires_at: datetime, now: datetime) -> None:
    """초대가 만료되지 않았는지 판정한다.

    Args:
        expires_at: 초대 만료 시각.
        now: 판정 기준 시각(호출측 시계를 그대로 받는다).
    Raises:
        AppException: now가 만료 시각을 지났으면 AuthErrorCode.AUTH_INVITE_EXPIRED.
    """
    if expires_at < now:
        raise AppException(AuthErrorCode.AUTH_INVITE_EXPIRED)


def ensure_invitation_store_active(store_status: str) -> None:
    """초대가 속한 매장이 소비(가입) 가능한 상태인지 판정한다.

    Args:
        store_status: 초대가 속한 매장의 현재 상태.
    Raises:
        AppException: ACTIVE/ONBOARDING이 아니면 AuthErrorCode.AUTH_STORE_NOT_ACTIVE.
    """
    if not is_connectable_store_status(store_status):
        raise AppException(AuthErrorCode.AUTH_STORE_NOT_ACTIVE)


def ensure_invitation_member_allowed(member_status: str, member_withdrawn_at: datetime | None) -> None:
    """초대를 쓰려는 회원이 허용 상태인지 판정한다.

    Args:
        member_status: 초대를 쓰려는 회원의 상태.
        member_withdrawn_at: 회원의 탈퇴 시각. 없으면 None.
    Raises:
        AppException: active가 아니거나 탈퇴 흔적이 있으면
            AuthErrorCode.AUTH_MEMBER_NOT_ALLOWED.
    """
    if member_status != "active" or member_withdrawn_at is not None:
        raise AppException(AuthErrorCode.AUTH_MEMBER_NOT_ALLOWED)


def ensure_no_active_membership(member_has_active_membership: bool) -> None:
    """회원이 이미 다른 매장에 활성 멤버십을 가지지 않았는지 판정한다.

    Args:
        member_has_active_membership: 회원이 이미 활성 멤버십을 가졌는지 여부.
    Raises:
        AppException: 이미 가졌으면 AuthErrorCode.AUTH_MEMBER_ALREADY_HAS_STORE.
    """
    if member_has_active_membership:
        raise AppException(AuthErrorCode.AUTH_MEMBER_ALREADY_HAS_STORE)
