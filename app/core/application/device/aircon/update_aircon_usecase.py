"""에어컨 필드 수정 유스케이스."""

from uuid import UUID
from app.core.domain.services.device.aircon_service import AirconService
from app.core.domain.models.device import Aircon


class UpdateAirconUsecase:
    """에어컨 필드 수정 유즈케이스.

    실행 흐름:
        1. 매장 소속 검증 (AirconService.update 내부의 find_aircon)
        2. 제공된 필드만 부분 수정 후 반환
    """

    def __init__(self, aircon_service: AirconService):
        # 도메인 서비스를 생성자 주입 — 유스케이스는 구현 세부를 모르고 계약에만 의존.
        self._aircon_service = aircon_service

    def execute(self, store_id: UUID, aircon_id: UUID, fields: dict) -> Aircon:
        # 조율 지점: 소속 검증·부분병합 규칙 전부 도메인 서비스로 위임(여기선 판단 없음).
        return self._aircon_service.update(store_id, aircon_id, fields)
