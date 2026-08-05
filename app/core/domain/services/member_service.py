"""매장 연결 키(초대) 소비가 강제하는, 한 엔티티에 담기지 않는 member 판정.

목적: 저장소가 쥐고 있던 업무 판정(초대를 쓰려는 회원의 상태)을 어댑터에서 걷어내 여기로
      옮긴다. "여러 엔티티(초대·회원)에 걸친 판정"이라 Member·Membership·StoreInvitation
      한쪽에 담기지 않는다.
핵심 책임:
- ensure_invitation_member_allowed: 초대 소비의 선행조건 중 **초대 한 행 밖**의 회원 쪽.
  같은 자리의 매장 쪽 판정과 하나로 합치지 않은 이유는 호출자가 그 사이에서 "다음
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

⚠️ **"연결 가능한 매장 상태" 판정도 여기 없다 — enum 이 진다**
   (`StoreStatus.is_connectable`). 2026-08-06 전에는 같은 조건이 `is_connectable_store_status`
   (원시 문자열 → enum 승격 + `try/except ValueError`) 로 여기 한 벌 더 살았고, 그것을
   `ensure_store_invitable`·`ensure_invitation_store_active`·`membership_rules_service.
   ensure_store_connectable` 셋이 감싸고 있었다. 셋 다 몸이 같고 에러 코드만 달랐으며
   호출부가 각각 하나뿐이라, 판정은 enum 프로퍼티 하나로 모으고 코드는 호출부가 직접
   던지게 인라인했다(`create_store_invitation_usecase` = STORE_NOT_CONNECTABLE ·
   `redeem_store_invitation_usecase` = AUTH_STORE_NOT_ACTIVE · `membership_helpers` =
   MEMBERSHIP_CONFLICT — 셋은 서로 다른 API 계약이라 합칠 수 없다). 문자열 방어도 함께
   걷혔다: `ck_stores_status` CHECK 가 초기 스키마부터 `StoreStatus` 어휘 넷과 정확히
   같아 `ValueError` 가 날 수 없다.
부작용: 없음 — 판정 결과로 AppException을 던지거나 조용히 반환할 뿐, 아무것도 바꾸지 않는다.
주요 협력자: 포트 없음. 호출자(유스케이스)가 이미 읽어 둔 원시값을 받아 판정만 내린다
      (도메인이 ORM Row를 몰라도 되게, 값 추출은 어댑터가 하고 여기엔 원시값만 온다).
"""

from datetime import datetime

from app.core.domain.models.member.member import is_usable_state

from app.common.error import AppException, AuthErrorCode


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
