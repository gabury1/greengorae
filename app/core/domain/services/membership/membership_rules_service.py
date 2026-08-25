"""domain · Service — 회원↔매장 소속의 "연결 가능·마지막 owner" 판정.

어떤 판정을 소유하는가: 규칙들이 멤버십 한 행(엔티티)에 담기지 않는다 — 매장의 다른 소속
전체를 함께 봐야 하거나(마지막 owner), 멤버십이 아직 없는 회원을 봐야 한다(연결
가능). 그래서 이 판정은 Membership/Member 엔티티가 아니라 여기(도메인 서비스)가 진다.

한 회원은 여러 매장에 동시에 active 일 수 있다 — 다점포 점주·겸직이 정상 운영이라 소속 개수를
막는 규칙은 두지 않는다. 매장별 중복 행은 DB의 `uq_memberships_member_id_store_id`가 막는다.

- 판정에 필요한 사실은 이미 조회된 값(bool·str|None)으로 인자를 받는다 — DB 조회(session)는
  이 파일에 없다. "마지막 owner인가"를 세려면 실제로는 DB를 봐야 하지만, 그 조회 자체는
  `membership_helpers`(session을 받는 SQL 헬퍼)의 몫이고, 여기는 조회 *결과*를 받아 그것만으로
  판정한다 — 그래야 이 판정을 DB 없이 단위 테스트할 수 있고, 호출 경로가 여럿이어도
  "만약 있으면 던진다"가 한 벌로 남는다.
- 부작용은 예외를 던지는 것과 실패 시 즉시 반환하는 것뿐 — 아무것도 쓰지 않는다(조회·저장은
  호출자 몫).
- **포트를 안 든다.** 판정의 재료인 bool 은 어댑터의 SQL 이 같은 트랜잭션 안에서 세어 넘긴
  값이고, 그 판정도 그 트랜잭션 안에서 나야 뒤이은 쓰기와 어긋나지 않는다. 여기가 포트를
  들어 스스로 읽으면 그 읽기가 경계 밖으로 나간다.
- NOTE **재료 셋 중 락이 붙은 것은 하나다.** `ensure_member_connectable` 의 재료만
  `membership_helpers._fetch_member_connectable` 이 `with_for_update()` 로 `members` 행을
  잠근 채 읽는다. `ensure_not_last_owner` 의 재료 둘(`membership_helpers.
  _fetch_has_last_owner_conflict` · `PostgresMembershipRepository.
  _ensure_membership_not_last_owner`)은 잠그지 않는다 — 그래서 한 매장의 owner 둘을 동시에
  강등하면 둘 다 *"남은 owner 가 있다"* 를 읽고 통과해 활성 owner 가 0명이 된다.
  **아직 안 닫은 결함이다.** 세는 SELECT 에 `with_for_update()` 만 얹어서는 안 닫힌다 —
  그 술어는 충돌이 **있을 때만** 행을 내고, 0행을 매치한 `SELECT … FOR UPDATE` 는 아무것도
  안 잠근다(`postgres_membership_repository` 모듈 docstring 의 2026-08-06 실측). 닫으려면
  그 매장의 owner 행 전부나 매장 행을 잠가야 하고, 그때 `members` → `stores` 락 순서
  (`ensure_member_and_store_connectable` 이 세운 것)를 다시 재야 한다.
- 실패는 `AppException(<코드>)`를 직접 던진다(전용 도메인 예외 타입을 거치지 않는다). 이
  판정들이 나르는 실패(마지막 owner·중복 소속·회원/멤버십 상태 충돌)는 member 도메인이
  소유하므로 `MemberErrorCode`를 여기서 바로 실어도 무방하다 — 어댑터 경계
  (`app.common.error.error_handler`)에서 코드→HTTP로 번역하는 한 곳만 지키면 된다(Exception
  부품 §7). 매장 부재만 이 카탈로그를 쓰지 않는다 — 이 파일만의 실패가 아니라 여러
  application/domain 호출자가 공유하는 실패라 store 카탈로그의
  `StoreErrorCode.STORE_NOT_FOUND` 로 던진다(D-통일 — 초대 발급·폐기 경로가 내는
  "그런 매장 없음"과 같은 코드다).
- NOTE **"연결 가능한 매장 상태(ACTIVE/ONBOARDING)"인지 묻는 `ensure_*` 를 여기 두지 마라.**
  조건의 정본은 `StoreStatus.is_connectable` 하나이고, 그것을 감싸는 함수는 몸이 같고
  에러 코드만 달라지는데 호출부가 각각 하나뿐이라 공유가 없다. 유일한 호출부
  (`adapters/outbound/persistence/membership_helpers.ensure_member_and_store_connectable`)
  가 enum 에 직접 묻고 `MEMBERSHIP_CONFLICT` / `STORE_NOT_FOUND` 를 그 자리에서 던진다.
  다시 감싸면 같은 조건이 두 벌이 된다.
"""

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
