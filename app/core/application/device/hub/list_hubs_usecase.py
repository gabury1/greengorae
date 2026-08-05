"""매장별 허브 목록 조회 유스케이스."""

from uuid import UUID
from app.core.domain.services.device.hub_service import HubService
from app.core.application.device.result import HubDetailResult


class ListHubsUsecase:
    """한 매장에 등록된 허브 전부를 화면 모양으로 낸다.

    이 레이어는 규칙 판단을 하지 않는다 — 조회 규칙은 `HubService` 가 소유한다.
    필터링·정렬 같은 규칙이 필요해지면 여기가 아니라 서비스에 넣어라.
    """

    def __init__(self, hub_service: HubService):
        # 도메인 서비스를 주입받아 보관 — 구체 저장소를 몰라도 되게(의존성 역전).
        self._hub_service = hub_service

    def execute(self, store_id: UUID) -> list[HubDetailResult]:
        """1. 매장에 등록된 허브를 `HubService` 로 조회한다.
        2. 한 대씩 화면 계약으로 옮긴다 — 엔티티를 그대로 내보내지 않는다.

        Args:
            store_id: 목록의 경계가 되는 매장.

        Returns:
            허브 상세의 목록. 허브가 없는 매장은 빈 목록이며 정상이다.
        """
        return [HubDetailResult.of(hub) for hub in self._hub_service.list_by_store(store_id)]
