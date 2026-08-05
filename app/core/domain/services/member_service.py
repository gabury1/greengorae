"""매장 연결 키(초대) 발급·소비가 강제하는, 한 엔티티에 담기지 않는 member 판정.

목적: 저장소가 쥐고 있던 업무 판정(연결 키 발급 대상 매장의 존재·상태, 초대를 쓰려는
      매장·회원의 상태)을 어댑터에서 걷어내 여기로 옮긴다. 셋 다 "엔티티를 세울지
      정하는 게이트"(StoreInvitation을 만들기 전 매장 상태 확인)이거나 "여러 엔티티
      (초대·매장·회원)에 걸친 판정"이라 Member·Membership·StoreInvitation 한쪽에 담기지 않는다.
핵심 책임:
- is_connectable_store_status: "연결 가능한 매장 상태"라는 조건 하나의 정본(bool만 낸다).
- ensure_store_invitable: 연결 키 발급 대상 매장의 존재·상태 판정.
- ensure_invitation_store_active / ensure_invitation_member_allowed: 초대 소비의 선행조건
  중 **초대 한 행 밖**의 둘. 하나로 합치지 않고 쪼갠 이유는 호출자가 그 사이에서 "다음
  판정에 필요한 조회를 할지 말지"를 지연 평가하기 때문이다(뒤쪽 조건은 앞이 통과했을
  때만 조회한다). 판정 순서가 곧 에러코드 계약이라 그 순서는 호출자가 쥔다.
  "회원이 이미 다른 매장에 소속됐는지"를 보던 판정은 20260728_0001에서 규칙째 철거했다
  — 한 회원은 여러 매장에 동시에 소속될 수 있다(다점포 점주·겸직).

⚠️ **초대 한 행으로 끝나는 판정(폐기·사용·만료)은 여기 없다 — 엔티티가 진다**
   (`StoreInvitation.ensure_usable`). 2026-08-02 전에는 같은 규칙이
   `ensure_invitation_not_revoked`/`not_used`/`not_expired` 로 여기 한 벌 더 살았고, 그
   사본을 유일하게 부르던 구 원자 `StoreInvitationRepository.redeem` 이 걷히면서 호출부가
   0이 됐다 — 규칙이 갈리는 것을 막으려고 함께 지웠다. 만료 경계(`<=`)나 판정 순서를
   고칠 일이 있으면 엔티티 한 곳만 고쳐라. 매장 존재 판정(`ensure_store_exists`)도 같은
   판에 걷혔다 — 폐기 유스케이스가 `StoreErrorCode.STORE_NOT_FOUND` 를 직접 던진다.
부작용: 없음 — 전부 판정 결과로 AppException을 던지거나 조용히 반환할 뿐, 아무것도
      바꾸지 않는다.
주요 협력자: 포트 없음. 호출자(유스케이스)가 이미 읽어 둔 원시값을 받아 판정만 내린다
      (도메인이 ORM Row를 몰라도 되게, 값 추출은 어댑터가 하고 여기엔 원시값만 온다).
"""

from datetime import datetime

from app.core.domain.models.member.member import is_usable_state
from app.core.domain.models.store.enums.store_status import StoreStatus

from app.common.error import AppException, AuthErrorCode, MemberErrorCode, StoreErrorCode


def is_connectable_store_status(store_status: str) -> bool:
    """매장이 신규/재활성 소속을 받아도 되는 상태인지만 판정한다.

    **조건의 정본은 `StoreStatus.is_connectable` 이다** — 여기는 원시 문자열을 그 어휘로
    좁혀 물어보는 얇은 층이다(2026-08-04 전에는 `("ACTIVE", "ONBOARDING")` 튜플을 여기
    한 벌 더 적고 있었다).

    매장 존재 여부는 여기서 판정하지 않는다(호출자가 이미 조회해 status 문자열을 쥐고
    있다는 전제) — 이 파일 안의 `ensure_store_invitable`·`ensure_invitation_store_active`뿐
    아니라 `app.core.domain.services.membership.membership_rules_service.ensure_store_connectable`
    (대시보드의 소속 생성/재활성 판정)도 이 함수를 그대로 가져다 쓴다. 같은 조건을 두 파일에
    따로 베껴두면 한쪽만 고치는 사고(정책 변경 시 드리프트)가 나므로 조건은 여기 하나로
    모으되, 실패 시 던지는 코드는 호출자별로 다르다(대시보드 소속 생성/재활성은
    MemberErrorCode.MEMBERSHIP_CONFLICT, 초대 발급은
    MemberErrorCode.STORE_NOT_CONNECTABLE, 초대 소비는 AuthErrorCode.AUTH_STORE_NOT_ACTIVE
    — 세 코드는 서로 다른 API 계약이라 하나로 합치면 그 중 하나의 응답이 바뀐다). 그래서 이
    함수는 bool만 돌려주고, 코드를 실어 던지는 건 각 호출자 몫으로 남긴다.

    Args:
        store_status: 매장의 현재 상태(매장이 존재한다는 전제로 이미 조회된 값).
            어휘 밖 문자열이면 `False` — 모르는 상태를 통과시키지 않는다.
    Returns:
        연결 가능한 상태면 True.
    """
    try:
        return StoreStatus(store_status).is_connectable
    except ValueError:
        return False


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
    if not is_usable_state(member_status, member_withdrawn_at):
        raise AppException(AuthErrorCode.AUTH_MEMBER_NOT_ALLOWED)
