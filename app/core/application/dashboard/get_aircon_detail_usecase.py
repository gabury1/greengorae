from uuid import UUID
from typing import Optional
from app.core.domain.services.aircon_service import AirconService
from app.core.domain.models.composite import AirconWithNodes

class GetAirconDetailUsecase:
    def __init__(self, aircon_service: AirconService):
        self._aircon_service = aircon_service

    def execute(self, store_id: UUID, aircon_id: UUID) -> Optional[AirconWithNodes]:
        return self._aircon_service.get_detail(store_id, aircon_id)
