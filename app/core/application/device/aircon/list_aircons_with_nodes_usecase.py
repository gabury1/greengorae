"""매장별 에어컨 목록(각 에어컨의 연결 노드 포함) 조회 유스케이스."""

from uuid import UUID
from app.core.domain.services.device.aircon_service import AirconService
from app.core.domain.models.composite import AirconWithNodes


class ListAirconsWithNodesUsecase:
    """매장별 에어컨 목록 조회 유즈케이스.

    실행 흐름:
        1. store_id로 해당 매장의 모든 에어컨 조회 (각 에어컨에 연결된 노드 포함)
    """

    def __init__(self, aircon_service: AirconService):
        # 도메인 서비스를 주입받아 보관(직접 저장소를 만들지 않음) — 의존성 역전 유지.
        self._aircon_service = aircon_service

    def execute(self, store_id: UUID) -> list[AirconWithNodes]:
        # 1. 매장 에어컨 전체 조회 (노드 포함)
        return self._aircon_service.list_by_store(store_id)
