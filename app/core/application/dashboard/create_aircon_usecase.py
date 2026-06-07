from uuid import UUID
from decimal import Decimal
from typing import Optional
from app.core.domain.services.aircon_service import AirconService
from app.core.domain.models.device import Aircon

class CreateAirconUsecase:
    def __init__(self, aircon_service: AirconService):
        self._aircon_service = aircon_service

    def execute(self, store_id: UUID, name: str, brand: str, protocol: str, rated_kw: Decimal, model: Optional[str] = None, install_location: Optional[str] = None) -> Aircon:
        return self._aircon_service.create(store_id, name, brand, protocol, rated_kw, model, install_location)
