"""에어컨 상세 조회 유스케이스 모듈."""

from uuid import UUID
from typing import Optional
from app.core.domain.services.device.aircon_service import AirconService
from app.core.domain.models.composite import AirconWithNodes


class GetAirconDetailUsecase:
    """에어컨 상세 조회 유즈케이스.

    실행 흐름:
        1. store_id + aircon_id로 에어컨 조회 (연결 노드 포함)
        2. 없으면 None 반환 (라우터에서 404 처리)
    """

    def __init__(self, aircon_service: AirconService):
        self._aircon_service = aircon_service

    def execute(self, store_id: UUID, aircon_id: UUID) -> Optional[AirconWithNodes]:
        # 조회 결과를 가공 없이 반환 — 미존재(None) 시 상태코드 매핑은 유스케이스 책임이 아니라
        # driving 어댑터(라우터)의 몫이라 여기서 예외로 승격하지 않는다.
        # 1. 에어컨 + 연결 노드 조회 (없으면 None)
        return self._aircon_service.get_detail(store_id, aircon_id)
