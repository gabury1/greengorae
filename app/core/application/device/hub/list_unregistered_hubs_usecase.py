"""미등록 허브 목록 조회 유스케이스."""

from app.core.domain.services.device.hub_service import HubService
from app.core.application.device.result import HubDetailResult


class ListUnregisteredHubsUsecase:
    """미등록 허브 목록 조회 유즈케이스.

    실행 흐름:
        1. store_id가 NULL인 허브 전체 조회 (MQTT로 자동등록됐지만 매장 미배정)

    이 레이어는 판정을 하지 않는다 — "미등록"의 정의도 HubService가 소유하고 여기선 결과를 그대로 반환한다.
    """

    def __init__(self, hub_service: HubService):
        # 도메인 서비스를 주입 — 구체 리포지토리를 유스케이스가 직접 알지 않게 하는 지점
        self._hub_service = hub_service

    def execute(self) -> list[HubDetailResult]:
        return [HubDetailResult.of(hub) for hub in self._hub_service.list_unregistered()]
