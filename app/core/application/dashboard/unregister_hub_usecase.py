from uuid import UUID
from app.core.domain.services.hub_service import HubService

class UnregisterHubUsecase:
    """허브 등록 해제 유즈케이스 (매장에서 허브 분리).

    실행 흐름:
        1. hub_id로 허브 조회 — 없으면 HUB_NOT_FOUND 에러
        2. 허브 소속 노드들의 aircon_id를 전부 NULL로 해제 (orphan 방지)
        3. 허브의 store_id를 NULL로 변경 (미등록 상태 복귀)
        4. 해제된 노드 수 반환
    """

    def __init__(self, hub_service: HubService):
        self._hub_service = hub_service

    def execute(self, hub_id: UUID, store_id: UUID) -> int:
        """Returns number of unpaired nodes."""
        # 1~4. 허브 조회 → 노드 해제 → store 분리 → 해제 수 반환
        return self._hub_service.unregister(hub_id, store_id)
