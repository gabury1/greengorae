# ══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case   [폴더: application/member]
# 왜 이 레이어인가: 대시보드 사용자·멤버십 CRUD 유스케이스들을 모아, 각 유스케이스가
#   DashboardUserRepository 포트를 '조율'해 한 흐름을 완성한다. 직접 I/O(DB/HTTP)는 없고
#   전부 포트 호출로 위임하며, 못 찾으면 AppException으로 도메인 에러코드를 던진다.
#   자기만의 무거운 사업규칙은 없고 not-found/self-lockout 같은 경계 판정만 얹는 조정자다.
# 의존 규칙: adapters→application→domain. application은 ports·domain·common만 import.
#   (fastapi·sqlalchemy·어댑터 구체클래스 직접 import 금지)
# 경계 점검: ✅ import는 app.common.error(크로스커팅)와 app.core.ports.* 계약뿐 —
#   구체 어댑터/프레임워크/인프라 참조 0. 저장소는 생성자로 주입받은 포트(Protocol)만 사용해
#   의존성 역전을 지킨다.
# ═══════════════════════════════════════════════════════
"""대시보드 회원/멤버십 관리 유스케이스 모음.

목적: 플랫폼 관리자 대시보드에서 사용자·매장 멤버십을 조회/생성/수정/정지/이관하는
      개별 유스케이스를 클래스 단위로 제공한다.
핵심 책임: 입력을 저장소 포트 호출로 조율하고, 결과 부재(None)를 도메인 에러코드로 승격,
           관리자가 스스로를 잠가버리는(self-lockout) 위험 동작을 차단한다.
주요 협력자:
  - port  : DashboardUserRepository (모든 영속화 위임의 대상)
  - port  : DashboardAdminSession, DashboardMember* 값들 (인증 주체·역할·상태 계약)
  - common: AppException / DashboardErrorCode (레이어 횡단 에러 표현)
"""

from uuid import UUID

from app.common.error import AppException, DashboardErrorCode
from app.core.ports.dashboard_auth import DashboardAdminSession
from app.core.ports.dashboard_user_repository import (
    DashboardInitialMembership,
    DashboardMembershipRole,
    DashboardMemberStatus,
    DashboardUserRepository,
)


class ListDashboardUsersUsecase:
    def __init__(self, repository: DashboardUserRepository):
        self.repository = repository

    def execute(
        self,
        *,
        query: str | None = None,
        status: DashboardMemberStatus | None = None,
        store_id: UUID | None = None,
        limit: int = 50,
    ):
        return self.repository.list_users(
            query=query,
            status=status,
            store_id=store_id,
            limit=limit,
        )


class GetDashboardUserUsecase:
    def __init__(self, repository: DashboardUserRepository):
        self.repository = repository

    def execute(self, member_id: UUID):
        user = self.repository.get_user(member_id)
        # 포트가 None을 반환 = 미존재. 유스케이스가 도메인 에러코드로 승격해 상단 어댑터가 404로 번역.
        if user is None:
            raise AppException(DashboardErrorCode.DASHBOARD_USER_NOT_FOUND)
        return user


class CreateDashboardUserUsecase:
    def __init__(self, repository: DashboardUserRepository):
        self.repository = repository

    def execute(
        self,
        *,
        email: str,
        name: str,
        phone: str | None,
        is_platform_admin: bool,
        membership: DashboardInitialMembership | None = None,
    ):
        return self.repository.create_user(
            email=email,
            name=name,
            phone=phone,
            is_platform_admin=is_platform_admin,
            membership=membership,
        )


class UpdateDashboardUserUsecase:
    def __init__(self, repository: DashboardUserRepository):
        self.repository = repository

    def execute(self, member_id: UUID, fields: dict, admin: DashboardAdminSession):
        # 수정을 저장소에 넘기기 전에, 요청자가 자기 자신의 관리 권한/계정을 스스로 없애는지 선차단.
        if _would_self_lockout(member_id, fields, admin):
            raise AppException(DashboardErrorCode.DASHBOARD_SELF_LOCKOUT_FORBIDDEN)
        user = self.repository.update_user(member_id, fields)
        if user is None:
            raise AppException(DashboardErrorCode.DASHBOARD_USER_NOT_FOUND)
        return user


class SuspendDashboardUserUsecase:
    def __init__(self, repository: DashboardUserRepository):
        self.repository = repository

    def execute(self, member_id: UUID, admin: DashboardAdminSession):
        # 자기 자신 정지 = 즉시 자기잠금이므로 금지. UUID 타입 불일치 대비 str로 비교.
        if str(member_id) == str(admin.member_id):
            raise AppException(DashboardErrorCode.DASHBOARD_SELF_LOCKOUT_FORBIDDEN)
        user = self.repository.suspend_user(member_id)
        if user is None:
            raise AppException(DashboardErrorCode.DASHBOARD_USER_NOT_FOUND)
        return user


class ListDashboardMembershipsUsecase:
    def __init__(self, repository: DashboardUserRepository):
        self.repository = repository

    def execute(self, member_id: UUID):
        memberships = self.repository.list_memberships(member_id)
        # None = 회원 자체가 없음(빈 리스트와 구분). 빈 멤버십은 []로 정상 반환됨.
        if memberships is None:
            raise AppException(DashboardErrorCode.DASHBOARD_USER_NOT_FOUND)
        return memberships


class CreateDashboardMembershipUsecase:
    def __init__(self, repository: DashboardUserRepository):
        self.repository = repository

    def execute(self, *, member_id: UUID, store_id: UUID, store_role: DashboardMembershipRole):
        # create_or_reactivate: 과거 아카이브된 멤버십이면 재활성, 없으면 신규 — 중복생성 방지는 포트 구현 몫.
        return self.repository.create_or_reactivate_membership(
            member_id=member_id,
            store_id=store_id,
            store_role=store_role,
        )


class UpdateDashboardMembershipUsecase:
    def __init__(self, repository: DashboardUserRepository):
        self.repository = repository

    def execute(self, *, member_id: UUID, membership_id: UUID, fields: dict):
        membership = self.repository.update_membership(
            member_id=member_id,
            membership_id=membership_id,
            fields=fields,
        )
        if membership is None:
            raise AppException(DashboardErrorCode.DASHBOARD_MEMBERSHIP_NOT_FOUND)
        return membership


class ArchiveDashboardMembershipUsecase:
    def __init__(self, repository: DashboardUserRepository):
        self.repository = repository

    def execute(self, *, member_id: UUID, membership_id: UUID):
        membership = self.repository.archive_membership(
            member_id=member_id,
            membership_id=membership_id,
        )
        if membership is None:
            raise AppException(DashboardErrorCode.DASHBOARD_MEMBERSHIP_NOT_FOUND)
        return membership


class TransferStoreOwnerUsecase:
    def __init__(self, repository: DashboardUserRepository):
        self.repository = repository

    def execute(self, *, store_id: UUID, member_id: UUID):
        return self.repository.transfer_store_owner(store_id=store_id, member_id=member_id)


# 순수 판정 헬퍼: 관리자가 '자기 자신'에게 self-lockout이 될 변경을 시도하는지 결정.
# 부작용 없음(입력만 보고 bool 반환)이라 도메인 규칙 성격이지만, self-lockout은 인증주체(admin)
# 맥락에 묶인 유스케이스 가드라 여기 두는 게 자연스럽다.
def _would_self_lockout(member_id: UUID, fields: dict, admin: DashboardAdminSession) -> bool:
    if str(member_id) != str(admin.member_id):
        return False
    # 자기 자신의 플랫폼 관리자 권한 회수 → 다음 요청부터 관리 불가.
    if fields.get("is_platform_admin") is False:
        return True
    # 자기 계정 정지 → 즉시 접근 불가.
    if fields.get("status") == "suspended":
        return True
    return False
