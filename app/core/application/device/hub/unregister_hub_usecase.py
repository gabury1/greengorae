"""허브 등록 해제 유스케이스 (매장에서 허브를 분리)."""

from uuid import UUID
from app.core.domain.services.device.hub_service import HubService


class UnregisterHubUsecase:
    """허브 등록 해제 유즈케이스 (매장에서 허브 분리).

    실행 흐름:
        1. hub_id로 허브 조회 — 없으면 HUB_NOT_FOUND 에러
        2. 허브 소속 노드들의 aircon_id를 전부 NULL로 해제 (orphan 방지)
        3. 허브의 store_id를 NULL로 변경 (미등록 상태 복귀)
        4. 해제된 노드 수 반환
    """

    def __init__(self, hub_service: HubService):
        # 도메인 서비스를 주입받는다(구체 인프라가 아님) → 의존성 역전 유지
        self._hub_service = hub_service

    def execute(self, hub_id: UUID, store_id: UUID) -> int:
        """허브 등록 해제를 도메인 서비스에 위임한다.

        Returns:
            해제된 노드 수.
        """
        # 위 1~4단계는 전부 도메인 서비스가 수행. 유스케이스는 조율만 하고
        # 규칙을 재구현하지 않는다(비즈니스 로직 중복 방지가 이 레이어의 핵심).
        return self._hub_service.unregister(hub_id, store_id)
