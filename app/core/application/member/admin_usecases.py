"""대시보드 회원/멤버십 관리 유스케이스 모음.

목적: 플랫폼 관리자 대시보드에서 사용자·매장 멤버십을 조회/생성/수정/정지/이관하는
      개별 유스케이스를 클래스 단위로 제공한다.
핵심 책임: 입력을 저장소 포트 호출로 조율하고, 결과 부재(None)를 도메인 에러코드로 승격,
           관리자가 스스로를 잠가버리는(self-lockout) 위험 동작을 차단한다. 저장소
           (postgres_admin_user/membership_repository·membership_helpers)가 불변식 위반을
           감지하면 `AppException(DashboardErrorCode.*)`를 이미 직접 던지므로, 이 계층은
           그걸 다시 번역하지 않는다 — 실패 지점(저장소·도메인 서비스)에서 채널 코드까지
           실어 던졌으니 여기서 잡아 다시 던질 이유가 없다(Exception 부품 §7: 번역은 어댑터
           경계 한 곳에 모은다 — 그 경계는 `app.common.error.error_handler`다).
주요 협력자:
  - port  : AdminUserRepository / AdminMembershipRepository (영속화 위임 대상, 관심사별로 분리)
  - port  : DashboardAdminSession, DashboardMember* 값들 (인증 주체·역할·상태 계약)
  - common: AppException / DashboardErrorCode (레이어 횡단 에러 표현)
"""

from uuid import UUID

from app.common.error import AppException, DashboardErrorCode
from app.core.domain.services.auth_service import normalize_email
from app.core.ports.external.dashboard_auth import DashboardAdminSession
from app.core.ports.repositories.admin_repository import (
    DashboardInitialMembership,
    DashboardMembershipRole,
    DashboardMemberStatus,
    AdminMembershipRepository,
    AdminUserRepository,
)


class ListUsersUsecase:
    def __init__(self, admin_user_repository: AdminUserRepository):
        self.admin_user_repository = admin_user_repository

    def execute(
        self,
        *,
        query: str | None = None,
        status: DashboardMemberStatus | None = None,
        store_id: UUID | None = None,
        limit: int = 50,
    ):
        return self.admin_user_repository.list_users(
            query=query,
            status=status,
            store_id=store_id,
            limit=limit,
        )


class GetUserUsecase:
    def __init__(self, admin_user_repository: AdminUserRepository):
        self.admin_user_repository = admin_user_repository

    def execute(self, member_id: UUID):
        user = self.admin_user_repository.get_user(member_id)
        # 포트가 None을 반환 = 미존재. 유스케이스가 도메인 에러코드로 승격해 상단 어댑터가 404로 번역.
        if user is None:
            raise AppException(DashboardErrorCode.DASHBOARD_USER_NOT_FOUND)
        return user


class CreateUserUsecase:
    def __init__(self, admin_user_repository: AdminUserRepository):
        self.admin_user_repository = admin_user_repository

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
        return self.admin_user_repository.create_user(
            email=normalize_email(email),
            name=name,
            phone=phone,
            is_platform_admin=is_platform_admin,
            membership=membership,
        )


class UpdateUserUsecase:
    def __init__(self, admin_user_repository: AdminUserRepository):
        self.admin_user_repository = admin_user_repository

    def execute(self, member_id: UUID, fields: dict, admin: DashboardAdminSession):
        # 수정을 저장소에 넘기기 전에, 요청자가 자기 자신의 관리 권한/계정을 스스로 없애는지 선차단.
        if _would_self_lockout(member_id, fields, admin):
            raise AppException(DashboardErrorCode.DASHBOARD_SELF_LOCKOUT_FORBIDDEN)
        # 이메일이 수정 대상이면 저장 전 정규화(strip+lower) — Create와 같은 소유자(B-2).
        # PATCH 세만틱 유지: fields에 email 키가 있을 때만 손대고 dict 경계는 그대로 둔다.
        if "email" in fields:
            fields["email"] = normalize_email(fields["email"])
        user = self.admin_user_repository.update_user(member_id, fields)
        if user is None:
            raise AppException(DashboardErrorCode.DASHBOARD_USER_NOT_FOUND)
        return user


class SuspendUserUsecase:
    def __init__(self, admin_user_repository: AdminUserRepository):
        self.admin_user_repository = admin_user_repository

    def execute(self, member_id: UUID, admin: DashboardAdminSession):
        # 자기 자신 정지 = 즉시 자기잠금. suspend는 fields={"status":"suspended"}의 특수화라
        # UpdateUserUsecase와 같은 판정 헬퍼로 합류한다(규칙 분기 방지).
        if _would_self_lockout(member_id, {"status": "suspended"}, admin):
            raise AppException(DashboardErrorCode.DASHBOARD_SELF_LOCKOUT_FORBIDDEN)
        user = self.admin_user_repository.suspend_user(member_id)
        if user is None:
            raise AppException(DashboardErrorCode.DASHBOARD_USER_NOT_FOUND)
        return user


class ListMembershipsUsecase:
    def __init__(self, admin_membership_repository: AdminMembershipRepository):
        self.admin_membership_repository = admin_membership_repository

    def execute(self, member_id: UUID):
        memberships = self.admin_membership_repository.list_memberships(member_id)
        # None = 회원 자체가 없음(빈 리스트와 구분). 빈 멤버십은 []로 정상 반환됨.
        if memberships is None:
            raise AppException(DashboardErrorCode.DASHBOARD_USER_NOT_FOUND)
        return memberships


class CreateMembershipUsecase:
    def __init__(self, admin_membership_repository: AdminMembershipRepository):
        self.admin_membership_repository = admin_membership_repository

    def execute(
        self,
        *,
        member_id: UUID,
        store_id: UUID,
        store_role: DashboardMembershipRole,
    ):
        # create_or_reactivate: 과거 아카이브된 멤버십이면 재활성, 없으면 신규 — 중복생성 방지는 포트 구현 몫.
        return self.admin_membership_repository.create_or_reactivate_membership(
            member_id=member_id,
            store_id=store_id,
            store_role=store_role,
        )


class UpdateMembershipUsecase:
    def __init__(self, admin_membership_repository: AdminMembershipRepository):
        self.admin_membership_repository = admin_membership_repository

    def execute(self, *, member_id: UUID, membership_id: UUID, fields: dict):
        membership = self.admin_membership_repository.update_membership(
            member_id=member_id,
            membership_id=membership_id,
            fields=fields,
        )
        if membership is None:
            raise AppException(DashboardErrorCode.DASHBOARD_MEMBERSHIP_NOT_FOUND)
        return membership


class ArchiveMembershipUsecase:
    def __init__(self, admin_membership_repository: AdminMembershipRepository):
        self.admin_membership_repository = admin_membership_repository

    def execute(self, *, member_id: UUID, membership_id: UUID):
        membership = self.admin_membership_repository.archive_membership(
            member_id=member_id,
            membership_id=membership_id,
        )
        if membership is None:
            raise AppException(DashboardErrorCode.DASHBOARD_MEMBERSHIP_NOT_FOUND)
        return membership


class TransferStoreOwnerUsecase:
    def __init__(self, admin_membership_repository: AdminMembershipRepository):
        self.admin_membership_repository = admin_membership_repository

    def execute(self, *, store_id: UUID, member_id: UUID):
        return self.admin_membership_repository.transfer_store_owner(store_id=store_id, member_id=member_id)


# 순수 판정 헬퍼: 관리자가 '자기 자신'에게 self-lockout이 될 변경을 시도하는지 결정.
# 부작용 없음(입력만 보고 bool 반환)이라 도메인 규칙 성격이지만, self-lockout은 인증주체(admin)
# 맥락에 묶인 유스케이스 가드라 여기 두는 게 자연스럽다.
def _would_self_lockout(
    member_id: UUID,
    fields: dict,
    admin: DashboardAdminSession,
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
