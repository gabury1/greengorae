"""허브 등록 유스케이스 모듈."""

from uuid import UUID
from app.core.domain.services.device.hub_service import HubService
from app.core.domain.models.device.hub import Hub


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
        # 검증(존재·미등록)과 배정을 한 도메인 호출로 위임 — 유스케이스는 규칙을 재현하지 않고
        # 도메인 서비스가 원자적으로 결정/반영하게 둔다(트랜잭션 경계·규칙이 한 곳에 모이도록).
        # 1~3. 허브 존재/미등록 검증 → 매장 배정
        return self._hub_service.register(mac_address, store_id, name)
