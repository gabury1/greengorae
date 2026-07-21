"""device 계열 usecase 공용 — hub 식별자(UUID 또는 MAC)를 MQTT 토픽용 MAC으로 해석."""
from uuid import UUID

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.services.hub_service import HubService


def resolve_hub_mac(hub_service: HubService, hub_id: str) -> str:
    """UUID면 DB 조회로 MAC 변환, UUID 아니면 MAC으로 간주해 그대로 반환."""
    # UUID 파싱 성공/실패를 형식 판별기로 사용 — 실패(ValueError)면 MAC 형식 문자열로 취급해
    # DB 조회 없이 그대로 통과시킨다(허브가 이미 MAC을 보낸 경로 지원).
    try:
        hub_uuid = UUID(hub_id)
    except ValueError:
        return hub_id  # 이미 MAC 형식
    hub = hub_service.get_by_id(hub_uuid)
    if hub is None:
        # 유효한 UUID지만 매핑 없음 = 도메인 에러로 승격(호출측 유스케이스가 일관된 에러 처리).
        raise AppException(DeviceErrorCode.HUB_NOT_FOUND)
    return hub.mac_address
