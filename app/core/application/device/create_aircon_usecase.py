import logging
from uuid import UUID
from decimal import Decimal
from typing import Optional
from app.core.domain.services.aircon_service import AirconService
from app.core.domain.models.device import Aircon

logger = logging.getLogger(__name__)

class CreateAirconUsecase:
    """에어컨 등록 유즈케이스.

    실행 흐름:
        1. store_id 존재 여부 검증 (AirconService 내부)
        2. 에어컨 레코드 생성 후 반환
    """

    def __init__(self, aircon_service: AirconService):
        self._aircon_service = aircon_service

    def execute(self, store_id: UUID, name: str, brand: str, protocol: str, rated_kw: Decimal, model: Optional[str] = None, install_location: Optional[str] = None) -> Aircon:
        # 1. store 존재 검증 + 2. 에어컨 생성
        aircon = self._aircon_service.create(store_id, name, brand, protocol, rated_kw, model, install_location)
        logger.info(
            "에어컨 등록",
            extra={"_obs": {
                "event": "aircon_created",
                "log_group": "audit",
                "payload": {
                    "store_id": str(aircon.store_id),
                    "aircon_id": str(aircon.id),
                    "brand": aircon.brand,
                    "protocol": aircon.protocol,
                },
            }},
        )
        return aircon
