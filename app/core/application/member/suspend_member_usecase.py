"""회원 정지 유스케이스.

목적: 관리자가 회원의 접근을 막는다. 관계는 유지되고 문만 잠긴다 — 풀면 돌아온다.
핵심 책임: 저장소에 전이를 요청하고, 대상 부재를 도메인 에러코드로 승격한다.
주의: 판정을 하지 않는다. "갈 수 있는 전이인가"는 Member 엔티티가, "마지막 owner인가"는
      도메인 서비스가, "자기 자신을 잠그는가"는 라우트의 `forbid_self_target` 이 진다.
      여기까지 왔다는 건 인가를 이미 통과했다는 뜻이다.
주요 협력자: AdminMemberRepository(전이·영속화 위임).
"""

from uuid import UUID

from app.common.error import AppException, MemberErrorCode
from app.core.ports.external.dashboard_auth import DashboardSession
from app.core.ports.repositories.admin_repository import AdminMemberRepository


class SuspendMemberUsecase:
    def __init__(self, admin_member_repository: AdminMemberRepository):
        self.admin_member_repository = admin_member_repository

    def execute(self, member_id: UUID, admin: DashboardSession):
        member = self.admin_member_repository.suspend_member(member_id)
        if member is None:
            raise AppException(MemberErrorCode.DASHBOARD_USER_NOT_FOUND)
        return member
