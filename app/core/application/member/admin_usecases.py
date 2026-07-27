"""대시보드 회원(계정) 관리 유스케이스 모음.

목적: 플랫폼 관리자 대시보드에서 회원 계정을 조회/생성/수정/정지하는
      개별 유스케이스를 클래스 단위로 제공한다.
핵심 책임: 입력을 저장소 포트 호출로 조율하고, 결과 부재(None)를 도메인 에러코드로 승격,
           관리자가 스스로를 잠가버리는(self-lockout) 위험 동작을 차단한다. 이 승격·차단이
           나르는 실패(회원 부재, self-lockout)는 member 도메인이 소유하므로
           `AppException(MemberErrorCode.*)`를 이 계층이 직접 던진다(전용 도메인 예외 타입을
           거치지 않는다) — 저장소가 던지는 것과 같은 카탈로그라 번역 지점이 흩어지지 않는다.
           HTTP로의 실제 번역은 여전히 어댑터 경계(`app.common.error.error_handler`) 한 곳의
           몫이다(Exception 부품 §7).
경계: 사람(`members` 행) 자체만 다룬다. 사람↔매장 **관계**와 그 관계를 여는 티켓(초대)은
      `application/membership/` 소관이다.
주요 협력자:
  - port  : AdminMemberRepository (영속화 위임 대상)
  - port  : DashboardSession, DashboardMember* 값들 (인증 주체·역할·상태 계약)
  - common: AppException / MemberErrorCode (레이어 횡단 에러 표현)
"""

from uuid import UUID

from app.common.error import AppException, MemberErrorCode
from app.core.domain.services.auth_service import normalize_email
from app.core.ports.external.dashboard_auth import DashboardSession
from app.core.ports.contracts.member import (
    DashboardInitialMembership,
    DashboardMemberStatus,
)
from app.core.ports.repositories.admin_repository import AdminMemberRepository


class ListMembersUsecase:
    def __init__(self, admin_member_repository: AdminMemberRepository):
        self.admin_member_repository = admin_member_repository

    def execute(
        self,
        *,
        query: str | None = None,
        status: DashboardMemberStatus | None = None,
        store_id: UUID | None = None,
        limit: int = 50,
    ):
        return self.admin_member_repository.list_members(
            query=query,
            status=status,
            store_id=store_id,
            limit=limit,
        )


class GetMemberUsecase:
    def __init__(self, admin_member_repository: AdminMemberRepository):
        self.admin_member_repository = admin_member_repository

    def execute(self, member_id: UUID):
        user = self.admin_member_repository.get_member(member_id)
        # 포트가 None을 반환 = 미존재. 유스케이스가 도메인 에러코드로 승격해 상단 어댑터가 404로 번역.
        if user is None:
            raise AppException(MemberErrorCode.DASHBOARD_USER_NOT_FOUND)
        return user


class CreateMemberUsecase:
    def __init__(self, admin_member_repository: AdminMemberRepository):
        self.admin_member_repository = admin_member_repository

    def execute(
        self,
        *,
        email: str,
        name: str,
        phone: str | None,
        is_platform_admin: bool,
        membership: DashboardInitialMembership | None = None,
    ):
        # 저장 전 이메일 정규화(strip+lower)를 여기서 수행 — 채널(DTO)이 아니라 유스케이스가
        # 단일 소유자다. non-HTTP 호출자도 같은 정규화를 거쳐 대소문자 중복 계정·pending 흡수
        # 불일치를 막는다(B-2). DTO는 형식 검증(422)만 남는다.
        return self.admin_member_repository.create_member(
            email=normalize_email(email),
            name=name,
            phone=phone,
            is_platform_admin=is_platform_admin,
            membership=membership,
        )


class UpdateMemberUsecase:
    def __init__(self, admin_member_repository: AdminMemberRepository):
        self.admin_member_repository = admin_member_repository

    def execute(self, member_id: UUID, fields: dict, admin: DashboardSession):
        # 수정을 저장소에 넘기기 전에, 요청자가 자기 자신의 관리 권한/계정을 스스로 없애는지 선차단.
        if _would_self_lockout(member_id, fields, admin):
            raise AppException(MemberErrorCode.DASHBOARD_SELF_LOCKOUT_FORBIDDEN)
        # 이메일이 수정 대상이면 저장 전 정규화(strip+lower) — Create와 같은 소유자(B-2).
        # PATCH 세만틱 유지: fields에 email 키가 있을 때만 손대고 dict 경계는 그대로 둔다.
        if "email" in fields:
            fields["email"] = normalize_email(fields["email"])
        user = self.admin_member_repository.update_member(member_id, fields)
        if user is None:
            raise AppException(MemberErrorCode.DASHBOARD_USER_NOT_FOUND)
        return user


class SuspendMemberUsecase:
    def __init__(self, admin_member_repository: AdminMemberRepository):
        self.admin_member_repository = admin_member_repository

    def execute(self, member_id: UUID, admin: DashboardSession):
        # 자기 자신 정지 = 즉시 자기잠금. suspend는 fields={"status":"suspended"}의 특수화라
        # UpdateUserUsecase와 같은 판정 헬퍼로 합류한다(규칙 분기 방지).
        if _would_self_lockout(member_id, {"status": "suspended"}, admin):
            raise AppException(MemberErrorCode.DASHBOARD_SELF_LOCKOUT_FORBIDDEN)
        user = self.admin_member_repository.suspend_member(member_id)
        if user is None:
            raise AppException(MemberErrorCode.DASHBOARD_USER_NOT_FOUND)
        return user


# 순수 판정 헬퍼: 관리자가 '자기 자신'에게 self-lockout이 될 변경을 시도하는지 결정.
# 부작용 없음(입력만 보고 bool 반환)이라 도메인 규칙 성격이지만, self-lockout은 인증주체(admin)
# 맥락에 묶인 유스케이스 가드라 여기 두는 게 자연스럽다.
def _would_self_lockout(
    member_id: UUID,
    fields: dict,
    admin: DashboardSession,
) -> bool:
    if str(member_id) != str(admin.member_id):
        return False
    # 자기 자신의 플랫폼 관리자 권한 회수 → 다음 요청부터 관리 불가.
    if fields.get("is_platform_admin") is False:
        return True
    # 자기 계정 정지 → 즉시 접근 불가.
    if fields.get("status") == "suspended":
        return True
    return False
