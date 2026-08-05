"""domain · Service — 회원↔매장 소속의 "연결 가능·마지막 owner" 판정.

어떤 판정을 소유하는가: 규칙들이 멤버십 한 행(엔티티)에 담기지 않는다 — 매장의 다른 소속
전체를 함께 봐야 하거나(마지막 owner), 멤버십이 아직 없는 회원을 봐야 한다(연결
가능). 그래서 이 판정은 Membership/Member 엔티티가 아니라 여기(도메인 서비스)가 진다.

한 회원은 여러 매장에 동시에 active 일 수 있다 — 다점포 점주·겸직이 정상 운영이라 소속 개수를
막는 규칙은 두지 않는다. 매장별 중복 행은 DB의 `uq_memberships_member_id_store_id`가 막는다.

- 판정에 필요한 사실은 이미 조회된 값(bool·str|None)으로 인자를 받는다 — DB 조회(session)는
  이 파일에 없다. "마지막 owner인가"를 세려면 실제로는 DB를 봐야 하지만, 그 조회 자체는
  `membership_helpers`(session을 받는 SQL 헬퍼)의 몫이고, 여기는 조회 *결과*를 받아 그것만으로
  판정한다 — 그래야 이 판정을 DB 없이 단위 테스트할 수 있고, membership_helpers가 호출 경로별로
  두 번 구현하던 "만약 있으면 던진다"를 하나로 합친다.
- 부작용은 예외를 던지는 것과 실패 시 즉시 반환하는 것뿐 — 아무것도 쓰지 않는다(조회·저장은
  호출자 몫).
- 상태 없음 — 포트를 주입받지 않으므로 클래스가 아니라 모듈 함수로 둔다.
- 실패는 `AppException(<코드>)`를 직접 던진다(전용 도메인 예외 타입을 거치지 않는다). 이
  판정들이 나르는 실패(마지막 owner·중복 소속·회원/멤버십 상태 충돌)는 member 도메인이
  소유하므로 `MemberErrorCode`를 여기서 바로 실어도 무방하다 — 어댑터 경계
  (`app.common.error.error_handler`)에서 코드→HTTP로 번역하는 한 곳만 지키면 된다(Exception
  부품 §7). 매장 부재(`StoreErrorCode.STORE_NOT_FOUND`)만 예외인데, 그 판정은 아래대로
  이 파일을 떠났다 — 매장 부재는 이 파일만의 것이 아니라 여러 application/domain 호출자가
  공유하는 실패라 member 카탈로그가 아니라 store 카탈로그로 던진다(D-통일 — 초대 발급·폐기
  경로가 내는 "그런 매장 없음"과 같은 코드다). 옮겨 간 자리도 그 코드를 그대로 쓴다.
- NOTE **"연결 가능한 매장 상태(ACTIVE/ONBOARDING)"인지 판정하던 `ensure_store_connectable`
  은 2026-08-06 에 걷혔다** — 조건의 정본은 `StoreStatus.is_connectable` 하나이고, 그것을
  감싸던 `ensure_*` 셋은 몸이 같고 에러 코드만 달랐는데 호출부가 각각 하나뿐이라 공유가
  없었다. 지금은 유일한 호출부(`adapters/outbound/persistence/membership_helpers.
  ensure_member_and_store_connectable`)가 enum 에 직접 묻고 `MEMBERSHIP_CONFLICT` /
  `STORE_NOT_FOUND` 를 그 자리에서 던진다. 되살리지 마라 — 다시 감싸면 같은 조건이
  두 벌이 된다.
"""

from app.common.error import AppException, MemberErrorCode, MembershipErrorCode


def ensure_active_membership_role_matches(*, current_role: str, requested_role: str) -> None:
    """이미 활성인 소속에 대한 재요청이 멱등인지, 역할을 바꾸려는 시도인지 판정한다.

    소속 부여는 멱등이어야 한다 — 같은 역할로 다시 요청하면 기존 소속을 그대로 돌려준다.
    반면 다른 역할을 요청하는 건 "부여"가 아니라 "변경"이고, 그건 이 경로가 아니라 멤버십
    수정(update_membership)이나 owner 이전(transfer_store_owner)이 맡는다. 승격·강등 방향은
    가리지 않는다 — 방향에 따라 허용을 갈랐다면 두 경로의 권한 검사가 갈라졌을 것이다.

    현재 역할은 이미 조회된 사실이라 인자로 받는다(조회는 `membership_helpers`의 SQL 몫).
    그래야 이 판정을 DB 없이 단위 테스트할 수 있고, 같은 규칙이 어댑터마다 복제되지 않는다.

    Args:
        current_role: 지금 활성인 소속의 역할(이미 조회된 값).
        requested_role: 이번 요청이 부여하려는 역할.
    Raises:
        AppException: 둘이 다르면
            MembershipErrorCode.ACTIVE_MEMBERSHIP_ROLE_CONFLICT(409)로 던진다.
    """
    if current_role != requested_role:
        raise AppException(MembershipErrorCode.ACTIVE_MEMBERSHIP_ROLE_CONFLICT)


def ensure_not_last_owner(*, has_no_remaining_active_owner: bool) -> None:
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


def ensure_member_connectable(*, member_connectable: bool) -> None:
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
