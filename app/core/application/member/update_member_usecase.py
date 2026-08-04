"""회원 수정 유스케이스.

목적: 관리자가 회원의 프로필·상태·권한을 고친다.
핵심 책임: 요청자가 자기 자신의 관리 접근을 스스로 끊는지 선차단하고, 요청 필드를 엔티티
      행위(`Member.change`)로 옮겨 정본 U 슬롯에 넘긴 뒤, 결과를 화면 계약으로 조립한다.
      **값의 정규화는 하지 않는다** — 이메일은 `Email` 값객체가 지고 DTO 가 이미 거쳤다.
주요 협력자: MemberRepository(정본 U), MembershipQueries(소속 투영), Member.change(요청→행위 갈래).
"""

from datetime import datetime
from uuid import UUID

from app.common.clock import utc_now
from app.common.error import AppException, MemberErrorCode
from app.core.domain.models.member.member import NOT_SENT
from app.core.ports.contracts.member import DashboardMember, dashboard_member_of
from app.core.ports.external.dashboard_auth import DashboardSession
from app.core.ports.queries.membership_queries import MembershipQueries
from app.core.ports.repositories.member_repository import MemberRepository


class UpdateMemberUsecase:
    def __init__(
        self,
        member_repository: MemberRepository,
        membership_queries: MembershipQueries,
        *,
        clock=utc_now,
    ):
        self.member_repository = member_repository
        self.membership_queries = membership_queries
        # 시각은 주입한다 — 어댑터가 `utc_now()` 를 직접 읽던 자리를 걷었다(clock 규약 §3·§4).
        self.clock = clock

    def execute(
        self,
        *,
        member_id: UUID,
        admin: DashboardSession,
        name: str | None = NOT_SENT,
        email: str | None = NOT_SENT,
        phone: str | None = NOT_SENT,
        status: str | None = NOT_SENT,
        is_platform_admin: bool | None = NOT_SENT,
    ) -> DashboardMember:
        """회원 한 명의 프로필·상태·권한을 고친다.

        1. 요청자가 자기 자신의 관리 접근을 스스로 끊는지 본다. 그러면 아무것도 시작하지 않는다.
        2. 아무 필드도 안 왔으면 거절한다. **저장소에 닿기 전이어야 한다** — 뒤로 미루면
           없는 회원에 빈 본문을 보낼 때 400 이 404 로 바뀐다.
        3. 대상 행을 잠그고 엔티티에 요청을 먹인다. 어느 키가 어느 행위인지는 `Member.change`
           가 가르고, 갈 수 있는 전이인지는 그 전이 메서드가 판정한다.
        4. 소속 투영을 읽어 화면 계약으로 조립한다.

        Args:
            member_id: 고칠 회원.
            admin: 인증된 관리자. 자기잠금 판정의 기준이 이 신원이다.
            name, email, phone, status, is_platform_admin: 부분 수정 필드. **안 보낸 것과
                `None` 을 보낸 것은 다르다** — 기본값이 `NOT_SENT` 인 이유이고, 전화번호에서
                그 둘은 "안 바꿈"과 "지움"으로 갈린다.
        Returns:
            고쳐진 회원 + 소속 투영.
        Raises:
            AppException: 자기잠금이면 `DASHBOARD_SELF_LOCKOUT_FORBIDDEN`, 빈 요청이면
                `DASHBOARD_INVALID_USER_PAYLOAD`, 회원이 없으면 `DASHBOARD_USER_NOT_FOUND`.
        """
        # 1. 요청자가 자기 손목을 자르는가
        if _would_self_lockout(member_id, admin, status=status, is_platform_admin=is_platform_admin):
            raise AppException(MemberErrorCode.DASHBOARD_SELF_LOCKOUT_FORBIDDEN)

        # 2. 아무것도 안 왔으면 저장소에 가지 않는다
        if all(value is NOT_SENT for value in (name, email, phone, status, is_platform_admin)):
            raise AppException(MemberErrorCode.DASHBOARD_INVALID_USER_PAYLOAD)

        # 3. 잠그고 먹인다 — 갈래를 여기서 다시 트면 값이 메서드를 거쳐 값으로 돌아온다
        now: datetime = self.clock()
        member = self.member_repository.update(
            member_id,
            lambda entity: entity.change(
                now=now,
                name=name,
                email=email,
                phone=phone,
                status=status,
                is_platform_admin=is_platform_admin,
            ),
        )
        # 응답의 `memberships` 배열은 매장을 조인한 투영이라 `Member` 엔티티로는 답이 안 된다.
        # ⚠️ 구현은 쓰기 트랜잭션이 커밋된 **뒤** 읽는다(전에는 같은 write_tx 안이었다) —
        # 그 사이 소속이 바뀌면 응답의 회원과 소속이 서로 다른 시점을 본다. 표시값이고 뒤에
        # 쓰기가 붙지 않아 감수한다(설계문서 "감수한 비용 — 원자성").
        memberships = self.membership_queries.list_memberships(member_id) or []
        return dashboard_member_of(member, memberships)


def _would_self_lockout(
    member_id: UUID,
    admin: DashboardSession,
    *,
    status: str | None,
    is_platform_admin: bool | None,
) -> bool:
    """이 수정이 요청자 자신의 대시보드 접근을 끊는지 판정한다.

    **여기가 이 판정의 종착지다**(구 docstring 의 "화이트리스트 배선이 끝나면 이 헬퍼도
    인가 층으로 합류한다"는 전방 포인터를 걷는다). 근거 셋:

    ① **판정 입력이 요청이다.** 엔티티 변화(mutate 뒤)로는 못 판정한다 —
       `is_platform_admin` 이 이미 False 인 자기 자신을 False 로 다시 보내면 엔티티는 안
       바뀌는데(`_set_platform_admin` 이 거부한다) 요청의 의도는 자기잠금이다. 그래서 값
       둘을 요청 그대로 받는다.
    ② **라우트 레벨 `forbid_self_target` 으로는 못 옮긴다.** 그쪽은 *대상이 나인가*만 보는
       선언적 가드고 DELETE(정지)처럼 **행위 자체가 곧 자기잠금**일 때만 성립한다. PATCH 는
       자기 이름을 고치는 정상 요청이 대부분이라 대상만으로는 막을 수 없다 — 막는 근거가
       **본문의 값**이다. 값을 보려면 의존성이 본문을 다시 파싱해야 하고, 그러면 422(DTO
       검증)와 403 의 순서가 뒤집힌다.
    ③ **저장소에 닿기 전에 발동해야 한다.** 대상 행을 잠근 뒤 던지면 자기잠금 시도가
       매번 락을 잡는다. `tests/unit/test_dashboard_member_usecases.py` 의 두 테스트가
       `repo.calls == []` 로 그 사실을 고정하고 있다.
    """
    if str(member_id) != str(admin.member_id):
        return False
    # 자기 자신의 플랫폼 관리자 권한 회수 → 다음 요청부터 관리 불가.
    if is_platform_admin is False:
        return True
    # 자기 계정 정지 → 즉시 접근 불가.
    if status == "suspended":
        return True
    return False
