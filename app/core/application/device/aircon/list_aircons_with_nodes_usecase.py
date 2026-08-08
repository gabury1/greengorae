"""application · Usecase — 매장별 에어컨 목록(각 에어컨의 연결 노드 포함)을 조회한다."""

from uuid import UUID

from app.core.application.device.result.composite_result import AirconWithNodesResult
from app.core.domain.services.device.aircon_service import AirconService


class ListAirconsWithNodesUsecase:
    """한 매장의 에어컨 전부를 각자의 노드 슬롯과 함께 화면 모양으로 낸다."""

    def __init__(self, aircon_service: AirconService):
        # 도메인 서비스를 주입받아 보관(직접 저장소를 만들지 않음) — 의존성 역전 유지.
        self.aircon_service = aircon_service

    def execute(self, store_id: UUID) -> list[AirconWithNodesResult]:
        """매장의 에어컨 전부를 각자의 연결 노드와 함께 화면 모양으로 낸다.

        1. 매장의 에어컨을 연결 노드까지 묶어 조회한다.
        2. 한 대씩 결과 타입으로 옮긴다.

        에어컨이 없는 매장은 빈 목록이다 — 정상이라 예외로 올리지 않는다.

        Args:
            store_id: 목록의 경계가 되는 매장.

        Returns:
            에어컨 상세와 슬롯 둘의 목록. 조회 순서는 서비스가 정한다.
        """
        return [
            AirconWithNodesResult.of(view)
            for view in self.aircon_service.list_by_store(store_id)
        ]
