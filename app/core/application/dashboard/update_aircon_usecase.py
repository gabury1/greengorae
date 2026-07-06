from uuid import UUID
from app.core.domain.services.aircon_service import AirconService
from app.core.domain.models.device import Aircon

class UpdateAirconUsecase:
    """에어컨 필드 수정 유즈케이스.

    실행 흐름:
        1. 매장 소속 검증 (AirconService.update 내부의 find_aircon)
        2. 제공된 필드만 부분 수정 후 반환
    """

    def __init__(self, aircon_service: AirconService):
        self._aircon_service = aircon_service

    def execute(self, store_id: UUID, aircon_id: UUID, fields: dict) -> Aircon:
        return self._aircon_service.update(store_id, aircon_id, fields)
