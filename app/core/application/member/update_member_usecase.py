"""회원 수정 유스케이스.

목적: 관리자가 회원의 프로필·상태·권한을 고친다.
핵심 책임: 요청자가 자기 자신의 관리 접근을 스스로 끊는지 선차단하고, 저장 전 이메일을
      정규화하고, PATCH 본문을 엔티티 행위(`mutate`)로 옮겨 정본 U 슬롯에 넘긴 뒤,
      결과를 화면 계약으로 조립한다.
주요 협력자: MemberRepository(정본 U), AdminQueries(소속 투영), auth_service.normalize_email,
      member_mutations.member_mutation.
"""

from datetime import datetime
from uuid import UUID

from app.common.clock import utc_now
from app.common.error import AppException, MemberErrorCode
from app.core.application.member.member_mutations import member_mutation
from app.core.domain.services.auth_service import normalize_email
from app.core.ports.contracts.member import DashboardMember, dashboard_member_of
from app.core.ports.external.dashboard_auth import DashboardSession
from app.core.ports.queries.admin_queries import AdminQueries
from app.core.ports.repositories.member_repository import MemberRepository


class UpdateMemberUsecase:
    def __init__(
        self,
        member_repository: MemberRepository,
        admin_queries: AdminQueries,
        *,
        clock=utc_now,
    ):
        self.member_repository = member_repository
        self.admin_queries = admin_queries
        # 시각은 주입한다 — 어댑터가 `utc_now()` 를 직접 읽던 자리를 걷었다(clock 규약 §3·§4).
        self.clock = clock

    def execute(self, member_id: UUID, fields: dict, admin: DashboardSession) -> DashboardMember:
        # 수정을 저장소에 넘기기 전에, 요청자가 자기 자신의 관리 권한/계정을 스스로 없애는지 선차단.
        if _would_self_lockout(member_id, fields, admin):
            raise AppException(MemberErrorCode.DASHBOARD_SELF_LOCKOUT_FORBIDDEN)
        # 빈 요청 거부 — 구 어댑터가 대상 행을 잠그기 **전에** 하던 검사다. 순서를 옮기면
        # 없는 회원에 빈 본문을 보낼 때 400 이 404 로 바뀐다.
        if not fields:
            raise AppException(MemberErrorCode.DASHBOARD_INVALID_USER_PAYLOAD)
        # 이메일이 수정 대상이면 저장 전 정규화 — Create와 같은 소유자.
        # PATCH 세만틱 유지: fields에 email 키가 있을 때만 손대고 dict 경계는 그대로 둔다.
        if "email" in fields:
            fields["email"] = normalize_email(fields["email"])

        now: datetime = self.clock()
        member = self.member_repository.update(member_id, member_mutation(fields, now=now))
        # 응답의 `memberships` 배열은 매장을 조인한 투영이라 `Member` 엔티티로는 답이 안 된다.
        # ⚠️ 구현은 쓰기 트랜잭션이 커밋된 **뒤** 읽는다(전에는 같은 write_tx 안이었다) —
        # 그 사이 소속이 바뀌면 응답의 회원과 소속이 서로 다른 시점을 본다. 표시값이고 뒤에
        # 쓰기가 붙지 않아 감수한다(설계문서 "감수한 비용 — 원자성").
        memberships = self.admin_queries.list_memberships(member_id) or []
        return dashboard_member_of(member, memberships)


def _would_self_lockout(
    member_id: UUID,
    fields: dict,
    admin: DashboardSession,
) -> bool:
    """이 수정이 요청자 자신의 대시보드 접근을 끊는지 판정한다.

    **여기가 이 판정의 종착지다**(구 docstring 의 "화이트리스트 배선이 끝나면 이 헬퍼도
    인가 층으로 합류한다"는 전방 포인터를 걷는다). 근거 셋:

    ① **판정 입력이 요청이다.** 저장소 계약에서 `fields: dict` 가 사라져도 요청 본문은
       여기 그대로 있다 — 사라진 것은 포트의 dict 이지 usecase 의 dict 이 아니다. 엔티티
       변화(mutate 뒤)로는 못 판정한다: `is_platform_admin` 이 이미 False 인 자기 자신을
       False 로 다시 보내면 엔티티는 안 바뀌는데(`_set_platform_admin` 이 거부한다) 요청의
       의도는 자기잠금이다.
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
    if fields.get("is_platform_admin") is False:
        return True
    # 자기 계정 정지 → 즉시 접근 불가.
    if fields.get("status") == "suspended":
        return True
    return False
