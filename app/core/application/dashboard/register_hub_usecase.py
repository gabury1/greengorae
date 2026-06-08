from uuid import UUID
from app.core.domain.services.hub_service import HubService
from app.core.domain.models.device import Hub

class RegisterHubUsecase:
    """허브 등록 유즈케이스 (미등록 허브를 매장에 배정).

    실행 흐름:
        1. MAC으로 허브 조회 — 없으면 HUB_NOT_UNREGISTERED 에러
        2. 이미 다른 매장에 등록됐으면 HUB_ALREADY_REGISTERED 에러
        3. 허브의 store_id + name 업데이트 후 반환
    """

    def __init__(self, hub_service: HubService):
        self._hub_service = hub_service

    def execute(self, mac_address: str, store_id: UUID, name: str) -> Hub:
        # 1~3. 허브 존재/미등록 검증 → 매장 배정
        return self._hub_service.register(mac_address, store_id, name)
