"""회원 생성 유스케이스 — 관리자가 대시보드에서 계정을 미리 만든다.

목적: 아직 소셜 로그인을 하지 않은 회원을 관리자가 등록한다(초기 매장 소속을 함께 줄 수 있다).
핵심 책임: 저장 전 이메일 정규화. 그 외 판정(이메일 중복·매장 연결 가능)은 저장소 트랜잭션이 진다.
주의: 정규화 소유자가 채널(DTO)이 아니라 이 계층이다 — non-HTTP 호출자도 같은 정규화를 거쳐야
      대소문자만 다른 중복 계정이 생기지 않는다. DTO에는 형식 검증(422)만 남는다.
      ※ 정규화 규칙 자체는 Email 값객체로 옮기는 것이 옳다(도메인이 소유). 아직 배선 전이다.
주요 협력자: AdminMemberRepository(영속화 위임), auth_service.normalize_email.
"""

from app.core.domain.services.auth_service import normalize_email
from app.core.ports.contracts.member import DashboardInitialMembership
from app.core.ports.repositories.admin_repository import AdminMemberRepository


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
        return self.admin_member_repository.create_member(
            email=normalize_email(email),
            name=name,
            phone=phone,
            is_platform_admin=is_platform_admin,
            membership=membership,
        )
