"""application · Usecase — 아직 어느 매장에도 안 붙은 허브 전부를 화면 모양으로 낸다.

MQTT 로 자기를 알렸지만 매장 배정 전인 허브의 대기열을 화면 계약으로 옮긴다.

- `HubService`(미등록 허브 조회)를 한 번 불러 화면 모양으로 옮긴다.
- 규칙은 짓지 않는다 — "미등록"의 정의(`store_id`가 NULL)는 `HubService`가 소유한다.
"""

from app.core.domain.services.device.hub_service import HubService
from app.core.application.device.result.hub_detail_result import HubDetailResult


class ListUnregisteredHubsUsecase:
    """아직 어느 매장에도 안 붙은 허브 전부를 화면 모양으로 낸다."""

    def __init__(self, hub_service: HubService):
        self.hub_service = hub_service

    def execute(self) -> list[HubDetailResult]:
        """1. 매장 미배정 허브를 `HubService` 로 조회한다.
        2. 한 대씩 화면 계약으로 옮긴다.

        매장 인자가 없는 것이 의도다 — 대기열은 매장에 속하기 전의 것이라 경계가 없다.

        Returns:
            허브 상세의 목록. 대기열이 비면 빈 목록이며 정상이다.
        """
        return [HubDetailResult.of(hub) for hub in self.hub_service.list_unregistered()]
