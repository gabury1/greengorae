"""에어컨 상세 조회 유스케이스 모듈."""

from typing import Optional
from uuid import UUID

from app.core.application.device.result import AirconWithNodesResult
from app.core.domain.services.device.aircon_service import AirconService


class GetAirconDetailUsecase:
    """에어컨 한 대와 거기 물린 노드 슬롯을 화면 모양으로 낸다."""

    def __init__(self, aircon_service: AirconService):
        self._aircon_service = aircon_service

    def execute(self, store_id: UUID, aircon_id: UUID) -> Optional[AirconWithNodesResult]:
        """1. 매장 경계 안에서 에어컨과 연결 노드를 조회한다.
        2. 없으면 None 을 그대로 낸다 — 상태코드 매핑은 라우터의 몫이라 예외로 안 올린다.
        3. 있으면 결과 타입으로 옮긴다.

        3번이 이 유즈케이스의 일이다. 전에는 서비스가 준 포트 뷰를 그대로 흘렸고,
        그 뷰가 도메인 엔티티를 통째로 품어서 `setpoint_offset`·`install_note` 같은
        내부 필드가 곧 API 계약이 됐다(격자 §2).

        Args:
            store_id: 매장 경계. 서비스에 함께 넘겨 남의 매장 에어컨 조회를 막는다.
            aircon_id: 조회할 에어컨.

        Returns:
            에어컨 상세와 슬롯 둘. 그 매장에 없는 에어컨이면 None.
        """
        view = self._aircon_service.get_detail(store_id, aircon_id)
        return AirconWithNodesResult.of(view) if view is not None else None
