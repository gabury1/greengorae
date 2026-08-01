"""StoreInvitation 정본 포트 — 매장 연결 키의 발급·폐기·소비.

**CRUD 슬롯을 전부 비운다.** 연결 키를 만지는 세 동작이 전부 여러 행·여러 테이블에 걸쳐
있어 C/R/U/D 로 쪼개면 그 사이가 창이 된다:
  · `issue`  — 열린 초대 일괄 폐기 + 새 행 INSERT (부분 UNIQUE 슬롯을 두 문장이 다툰다)
  · `revoke` — 조건부 다중행 UPDATE. rowcount 가 곧 HTTP 본문이다
  · `redeem` — 초대 소진 마킹 + 소속 INSERT, 두 테이블

읽기 슬롯도 없다. 초대는 **읽고 나서 반드시 쓴다**(소비·폐기) — 조회로 답하면 그 사이에
다른 요청이 같은 키를 소비한다. 원본 키는 저장되지 않으므로(해시만) "초대 목록" 화면도 없다.
"""

from datetime import datetime
from typing import Protocol, runtime_checkable
from uuid import UUID

from app.core.domain.models.auth.read_models import AuthMembershipContext
from app.core.domain.models.member.enums.store_role import StoreRole
from app.core.domain.models.member.store_invitation import StoreInvitation


@runtime_checkable
class StoreInvitationRepository(Protocol):
    def issue(self, invitation: StoreInvitation) -> None:
        """연결 키 한 장을 발급한다 — 같은 매장·역할의 열린 초대를 먼저 전부 폐기한다.

        ⚠️ **`created_at` 만은 엔티티 값을 쓰지 않는다.** `StoreInvitation.issue()` 가 이미
        `created_at=now`(앱 시계)를 채워 오지만, 이 어댑터는 `server_default now()`(DB 시계)를
        받는다. 아래 쿨다운이 `created_at > now() - 30s` 로 **DB 시계끼리** 비교하기
        때문이다 — 앱 시계로 찍으면 skew 만큼 스로틀이 어긋난다(앱이 뒤처지면 30초를 못
        채우고 새고, 앞서면 30+Δ초 잡힌다. 2026-08-01 라이브 Postgres 실측). 규약 정본은
        `app/common/clock.py` §4·§6.

        `created_by_member_id` 는 **있으면 좋은 값**이다. 그 회원이 `members` 에 없으면
        (삭제·dev 엣지) FK 위반 500 대신 `null` 로 낮춘다 — 발급 자체는 막지 않는다.

        Raises:
            AppException: 대상 매장이 없으면 StoreErrorCode.STORE_NOT_FOUND. 매장이 있어도
                연결 가능한 운영 상태(ACTIVE/ONBOARDING)가 아니면
                MemberErrorCode.STORE_NOT_CONNECTABLE. 같은 매장의 owner 연결 키를
                쿨다운(30초) 안에 다시 발급하려 하면 MemberErrorCode.INVITATION_RATE_LIMITED.
        """
        ...

    def revoke(self, *, store_id: UUID, invite_role: StoreRole) -> int:
        """조건에 맞는 **열린** 초대를 일괄 무효화한다. 조건이 이름에 있던 `revoke_open` 의 개명.

        `now` 인자를 두지 않는다 — 이 문장은 `expires_at > now()` 로 거르고
        `revoked_at = now()` 로 찍는데 **둘 다 DB 시계**이고, `store_invitations` 의 시각을
        앱 시계로 옮기지 않기로 한 판정(clock 규약 §6)이 여기에도 그대로 걸린다. 안 쓸 인자를
        받으면 다음 사람이 그 값을 `.values()` 로 잇는다.

        ⚠️ **`issue` 의 일괄 폐기와 조건이 다르다.** 이쪽만 `expires_at > now()` 를 건다 —
        만료된 열린 행은 이 경로로 절대 정리되지 않고 부분 UNIQUE 슬롯을 계속 점유한다.
        비대칭이 그대로 옮겨왔다(있는 그대로 적는다. 고치는 것은 별건이다).

        Raises:
            AppException: 대상 매장이 없으면 StoreErrorCode.STORE_NOT_FOUND. 매장 **상태는
                가리지 않는다** — 비활성 매장에 남은 초대도 폐기는 허용한다.
        Returns:
            실제로 폐기된 행 수. 이 값이 그대로 HTTP 본문(`revoked_count`)이 된다.
        """
        ...

    def redeem(self, *, code: str, member_id: UUID, now: datetime) -> AuthMembershipContext:
        """연결 키를 소비해 그 매장의 소속을 만든다.

        `code` 는 **원본 키**다(해시가 아니다). 대조 형태로 옮기는 것은 시크릿을 쥔 이
        어댑터의 몫이다.

        `now` 는 저장되지 않는다 — `Membership.grant()` 가 요구하는 값이라 엔티티를 세우는
        데만 쓰고, `memberships` 의 시각 두 컬럼은 `server_default now()`(DB 시계)를 받는다.
        `WorkOrder.schedule` 과 같은 자리다("엔티티가 값을 들고 오지만 저장을 지시하지 않는다").

        ⚠️ **반환이 조회 투영이다 — 명시적 예외 3번째다**(앞의 둘: `WorkOrder.close`,
        `Auth.seed_dev_context`). `Membership` 만 돌려주면 호출자(`JoinStoreUsecase`)가
        세션을 열기 위해 회원·매장을 다시 읽어야 하는데, 한 회원이 여러 매장에 동시에 활성일
        수 있어(20260728_0001) **member_id 만으로 다시 고르면 방금 합류한 매장이 아닐 수
        있다.** 커밋 뒤 재조회로 미루면 그 창이 열린다. 그래서 잠금을 쥔 채 읽은 세 행을
        그대로 싣는다.

        Raises:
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
