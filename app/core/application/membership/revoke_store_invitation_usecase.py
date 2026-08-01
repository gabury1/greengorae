"""매장 owner 초대(연결 키) 폐기 유스케이스.

목적: 특정 매장의 활성 owner 초대를 무효화한다.
핵심 책임: StoreInvitationRepository 포트에 폐기를 위임하고, 폐기 건수를 담은 결과 DTO를
      구성해 반환.
주의: `now` 를 넘기지 않는다 — 그 문장은 `expires_at > now()` 로 거르고 `revoked_at = now()`
      로 찍는데 **둘 다 DB 시계**다(clock 규약 §6). 안 쓸 인자를 받으면 다음 사람이 그 값을
      `.values()` 로 잇는다.
주요 협력자:
  - 포트: StoreInvitationRepository.revoke (실제 폐기 수행 지점)
  - 계약/DTO: StoreInvitationRevoked (유스케이스 결과 표현)
"""

from uuid import UUID

from app.core.domain.models.auth.read_models import StoreInvitationRevoked
from app.core.domain.models.member.enums.store_role import StoreRole
from app.core.ports.repositories.store_invitation_repository import StoreInvitationRepository

# owner 역할 초대만 폐기 대상. 유스케이스가 고정 상수로 못박아, 호출측이 임의 역할을
# 넘겨 다른 역할 초대를 건드리는 실수를 원천 차단한다.
_INVITE_ROLE = StoreRole.OWNER


class RevokeStoreInvitationUsecase:
    def __init__(self, store_invitation_repository: StoreInvitationRepository):
        self._store_invitation_repository = store_invitation_repository

    def execute(self, store_id: UUID) -> StoreInvitationRevoked:
        # 포트 경유로 실제 폐기 수행. revoked_count로 몇 건이 무효화됐는지 회신받아
        # (0이면 이미 없거나 폐기된 상태) 호출측이 결과를 알 수 있게 한다.
        revoked_count = self._store_invitation_repository.revoke(
            store_id=store_id,
            invite_role=_INVITE_ROLE,
        )
        return StoreInvitationRevoked(
            store_id=store_id,
            invite_role=_INVITE_ROLE,
            revoked_count=revoked_count,
        )
