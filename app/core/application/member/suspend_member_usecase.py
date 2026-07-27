"""회원 정지 유스케이스.

목적: 관리자가 회원의 접근을 막는다. 관계는 유지되고 문만 잠긴다 — 풀면 돌아온다.
핵심 책임: 정지를 상태 변경 요청으로 옮기고, 대상 부재를 도메인 에러코드로 승격한다.

주의: 저장소에 `suspend_member` 전용 경로를 두지 않는다. 배선 뒤로 그 경로가 하는 일이
      `update_member(id, {"status": "suspended"})` 와 **완전히 같아졌다** — 같은 잠금,
      같은 마지막 owner 검사, 같은 엔티티 호출, 같은 저장. 둘을 남겨두면 상태 규칙이
      바뀔 때 한쪽만 고치는 사고가 난다(오늘 걷어낸 11겹이 그렇게 번졌다).

      정지가 별도 엔드포인트(DELETE)인 것은 채널 사정이고, 저장 계층까지 갈래를 만들 이유는 아니다.
      판정도 여기서 하지 않는다 — 전이는 Member 엔티티가, 마지막 owner 는 도메인 서비스가,
      자기잠금은 라우트의 `forbid_self_target` 이 진다.
주요 협력자: AdminMemberRepository(상태 변경 위임).
"""

from uuid import UUID

from app.common.error import AppException, MemberErrorCode
from app.core.domain.models.member.member import MemberStatus
from app.core.ports.external.dashboard_auth import DashboardSession
from app.core.ports.repositories.admin_repository import AdminMemberRepository


class SuspendMemberUsecase:
    def __init__(self, admin_member_repository: AdminMemberRepository):
        self.admin_member_repository = admin_member_repository

    def execute(self, member_id: UUID, admin: DashboardSession):
        member = self.admin_member_repository.update_member(
            member_id,
            {"status": MemberStatus.SUSPENDED.value},
        )
        if member is None:
            raise AppException(MemberErrorCode.DASHBOARD_USER_NOT_FOUND)
        return member
