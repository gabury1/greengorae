"""application · Usecase — 매장에 등록된 허브 전부를 화면 모양으로 낸다.

대시보드가 한 매장의 허브 목록을 볼 수 있게, 조회 결과를 화면 계약으로 옮긴다. 규칙은
짓지 않는다 — 필터링·정렬 같은 규칙이 필요해지면 여기가 아니라 `HubService` 에 넣는다.

- 밟는 순서: `HubService` 로 매장별 허브를 조회 → 한 대씩 화면 계약으로 옮긴다.
- 규칙을 맡기는 도메인 서비스: `HubService`(매장별 허브 조회). 이 파일엔 판정이 없다.
- 트랜잭션을 열지 않는다 — 조회뿐이다.
"""

from uuid import UUID
from app.core.domain.services.device.hub_service import HubService
from app.core.application.device.result.hub_detail_result import HubDetailResult


class ListHubsUsecase:
    """한 매장에 등록된 허브 전부를 화면 모양으로 낸다."""

    def __init__(self, hub_service: HubService):
        self.hub_service = hub_service

    def execute(self, store_id: UUID) -> list[HubDetailResult]:
        """1. 매장에 등록된 허브를 `HubService` 로 조회한다.
        2. 한 대씩 화면 계약으로 옮긴다 — 엔티티를 그대로 내보내지 않는다.

        Args:
            store_id: 목록의 경계가 되는 매장.

        Returns:
            허브 상세의 목록. 허브가 없는 매장은 빈 목록이며 정상이다.
        """
        return [HubDetailResult.of(hub) for hub in self.hub_service.list_by_store(store_id)]
