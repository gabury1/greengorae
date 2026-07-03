"""device 계열 usecase 공용 — hub 식별자(UUID 또는 MAC)를 MQTT 토픽용 MAC으로 해석.

MQTT 토픽은 tempio/{hub_mac}/commands — UUID로 발행하면 허브가 구독하지 않아 유실된다.
FE는 hub UUID를 보내므로 서버가 MAC으로 해석해야 한다(auto/manual 제어 경로와 동일 규칙).
"""
from uuid import UUID

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.services.hub_service import HubService


def resolve_hub_mac(hub_service: HubService, hub_id: str) -> str:
    """UUID면 DB 조회로 MAC 변환, UUID 아니면 MAC으로 간주해 그대로 반환."""
    try:
        hub_uuid = UUID(hub_id)
    except ValueError:
        return hub_id  # 이미 MAC 형식
    hub = hub_service.get_by_id(hub_uuid)
    if hub is None:
        raise AppException(DeviceErrorCode.HUB_NOT_FOUND)
    return hub.mac_address
