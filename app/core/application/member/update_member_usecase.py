"""회원 수정 유스케이스.

목적: 관리자가 회원의 프로필·상태·권한을 고친다.
핵심 책임: 저장 전 이메일 정규화와, 요청자가 자기 자신의 관리 접근을 스스로 끊는지 선차단.
주의: 아직 `fields: dict` 를 그대로 저장소에 넘긴다. "무엇을 바꿀 수 있나"(화이트리스트)와
      상태 전이가 저장소에 남아 있어, `status="active"` 를 넣으면 `withdrawn_at` 이 지워져
      **탈퇴가 되돌려지는 뒷문**이 열려 있다. 배선이 끝나면 Member.change_profile 과
      전이 메서드가 그 자리를 대신하고, 아래 자기잠금 판정도 인가 층(forbid_self_target)으로 간다.
주요 협력자: AdminMemberRepository(영속화 위임), auth_service.normalize_email.
"""

from uuid import UUID

from app.common.error import AppException, MemberErrorCode
from app.core.domain.services.auth_service import normalize_email
from app.core.ports.external.dashboard_auth import DashboardSession
from app.core.ports.repositories.admin_repository import AdminMemberRepository


class UpdateMemberUsecase:
    def __init__(self, admin_member_repository: AdminMemberRepository):
        self.admin_member_repository = admin_member_repository

    def execute(self, member_id: UUID, fields: dict, admin: DashboardSession):
        # 수정을 저장소에 넘기기 전에, 요청자가 자기 자신의 관리 권한/계정을 스스로 없애는지 선차단.
        if _would_self_lockout(member_id, fields, admin):
            raise AppException(MemberErrorCode.DASHBOARD_SELF_LOCKOUT_FORBIDDEN)
        # 이메일이 수정 대상이면 저장 전 정규화 — Create와 같은 소유자.
        # PATCH 세만틱 유지: fields에 email 키가 있을 때만 손대고 dict 경계는 그대로 둔다.
        if "email" in fields:
            fields["email"] = normalize_email(fields["email"])
        member = self.admin_member_repository.update_member(member_id, fields)
        if member is None:
            raise AppException(MemberErrorCode.DASHBOARD_USER_NOT_FOUND)
        return member


def _would_self_lockout(
    member_id: UUID,
    fields: dict,
    admin: DashboardSession,
) -> bool:
    """이 수정이 요청자 자신의 대시보드 접근을 끊는지 판정한다.

    정지 경로는 라우트의 `forbid_self_target` 이 같은 일을 선언적으로 막는다. 여기가 아직
    dict 를 뒤지는 건 수정 경로가 `fields` 계약을 쓰기 때문이고, 화이트리스트 배선이 끝나면
    이 헬퍼도 그쪽으로 합류한다.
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
