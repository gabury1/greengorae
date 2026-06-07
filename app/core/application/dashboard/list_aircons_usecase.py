from uuid import UUID
from app.core.domain.services.aircon_service import AirconService
from app.core.domain.models.composite import AirconWithNodes

class ListAirconsUsecase:
    def __init__(self, aircon_service: AirconService):
        self._aircon_service = aircon_service

    def execute(self, store_id: UUID) -> list[AirconWithNodes]:
        raise NotImplementedError
