"""application · Result — 허브 한 대가 응용을 떠나 채널로 나가는 모양."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.core.domain.models.device.enums.device_status import DeviceStatus
from app.core.domain.models.device.hub import Hub


class HubDetailResult(BaseModel):
    """허브 한 대. 등록 응답과 목록 항목이 같은 모양을 쓴다.

    필드 이름이 외부 계약이다 — wire 스냅샷 셋이 바이트로 박제한다.

    NOTE `status`·`node_count` 는 저장값이 아니다. 앞은 어댑터가 표시용 판정을 담는
    자리가 있고(격자 G-4) 뒤는 목록 조회가 채운다. 이 타입은 엔티티가 든 값을 옮길
    뿐이라 그 사실을 바꾸지 않는다 — 가르는 것은 저장소 쪽 별건이다.
    """

    # 응답 본문 그 자체다 — 라우터가 이 타입을 그대로 통과시킨다.
    model_config = ConfigDict(frozen=True)

    id: UUID
    store_id: UUID | None = None  # 공장 등록만 된 허브는 None
    name: str  # 등록 전에는 MAC 이 그대로 이름이다
    mac_address: str  # 전역 유일(`uq_hubs_mac_address`). MQTT 토픽이 이 값을 쓴다
    firmware_version: str | None = None  # 하트비트가 실어 온다. 받기 전이면 None
    ip_address: str | None = None
    status: DeviceStatus
    node_count: int = 0
    last_seen_at: datetime | None = None  # 없으면 한 번도 안 붙은 허브
    created_at: datetime
    updated_at: datetime

    @classmethod
    def of(cls, hub: Hub) -> "HubDetailResult":
        """엔티티에서 화면 모양으로 옮긴다 — 필요한 것만 골라서."""
        return cls(
            id=hub.id,
            store_id=hub.store_id,
            name=hub.name,
            mac_address=hub.mac_address,
            firmware_version=hub.firmware_version,
            ip_address=hub.ip_address,
            status=hub.status,
            node_count=hub.node_count,
            last_seen_at=hub.last_seen_at,
            created_at=hub.created_at,
            updated_at=hub.updated_at,
        )
