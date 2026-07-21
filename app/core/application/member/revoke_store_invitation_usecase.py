# ══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case   [폴더: application/member]
# 왜 이 레이어인가: 매장 owner 연결 키(초대) 폐기라는 하나의 유스케이스를 조율한다.
#   자기 비즈니스 규칙은 없고, AuthRepository 포트에 폐기를 위임한 뒤 결과값
#   (StoreInvitationRevoked)로 포장해 돌려줄 뿐이다. driving측 호출과 도메인/인프라
#   사이의 조정자 역할이라 Application 레이어가 맞다.
# 의존 규칙: application → ports·domain 만. 어댑터/FastAPI/SQLAlchemy 등 인프라 직접 import 금지.
# 경계 점검: ✅ import가 app.core.ports.auth_repository(포트 계약)뿐이다. 실제 DB 접근은
#   포트 경유이고 구체 어댑터를 직접 참조하지 않는다. 의존성 역전 준수.
# ═══════════════════════════════════════════════════════
"""매장 owner 초대(연결 키) 폐기 유스케이스.

목적: 특정 매장의 활성 owner 초대를 무효화한다.
핵심책임: AuthRepository 포트에 폐기를 위임하고, 폐기 건수를 담은 결과 DTO를 구성해 반환.
주요 협력자:
  - 포트: AuthRepository.revoke_active_store_invitation (실제 폐기 수행 지점)
  - 계약/DTO: StoreInvitationRevoked (유스케이스 결과 표현)
"""

from uuid import UUID

from app.core.domain.models.auth import StoreInvitationRevoked
from app.core.ports.member_repository import MemberRepository

# owner 역할 초대만 폐기 대상. 유스케이스가 고정 상수로 못박아, 호출측이 임의 역할을
# 넘겨 다른 역할 초대를 건드리는 실수를 원천 차단한다.
_INVITE_ROLE = "owner"


class RevokeStoreInvitationUsecase:
    """매장 owner 연결 키 폐기 유즈케이스."""

    def __init__(self, member_repository: MemberRepository):
        self._member_repository = member_repository

    def execute(self, store_id: UUID) -> StoreInvitationRevoked:
        # 포트 경유로 실제 폐기 수행. revoked_count로 몇 건이 무효화됐는지 회신받아
        # (0이면 이미 없거나 폐기된 상태) 호출측이 결과를 알 수 있게 한다.
        revoked_count = self._member_repository.revoke_active_store_invitation(
            store_id=store_id,
            invite_role=_INVITE_ROLE,
        )
        return StoreInvitationRevoked(
            store_id=store_id,
            invite_role=_INVITE_ROLE,
            revoked_count=revoked_count,
        )
