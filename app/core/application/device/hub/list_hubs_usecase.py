"""매장별 허브 목록 조회 유스케이스."""

from uuid import UUID
from app.core.domain.services.device.hub_service import HubService
from app.core.application.device.result import HubDetailResult


class ListHubsUsecase:
    """매장별 허브 목록 조회 유즈케이스.

    실행 흐름:
        1. store_id로 해당 매장에 등록된 모든 허브 조회

    이 레이어는 규칙 판단을 하지 않는다 — 조회 규칙은 HubService가 소유하고 여기선 위임만 한다.
    필터링·정렬 같은 규칙이 필요해지면 여기가 아니라 서비스에 넣어라.
    """

    def __init__(self, hub_service: HubService):
        # 도메인 서비스를 주입받아 보관 — 구체 저장소를 몰라도 되게(의존성 역전).
        self._hub_service = hub_service

    def execute(self, store_id: UUID) -> list[HubDetailResult]:
        return [HubDetailResult.of(hub) for hub in self._hub_service.list_by_store(store_id)]
