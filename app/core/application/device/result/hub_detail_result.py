"""application · Result — 허브 한 대가 응용을 떠나 채널로 나가는 모양."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.core.domain.models.device.enums.device_status import DeviceStatus
from app.core.domain.models.device.hub import Hub


class HubDetailResult(BaseModel):
    # 응답 본문 그 자체다 — 라우터가 이 타입을 그대로 통과시킨다.
    model_config = ConfigDict(frozen=True)

    """허브 한 대. 등록 응답과 목록 항목이 같은 모양을 쓴다.

    NOTE **필드 이름이 외부 계약이다.** wire 스냅샷 `dashboard_register_hub`·
    `dashboard_list_hubs`·`dashboard_list_unregistered_hubs` 가 바이트로 박제한다.

    NOTE **두 필드는 저장값이 아니라 파생값이다.** `node_count` 는 목록 조회가 채우고,
    `status` 는 어댑터가 표시용 판정(`effective_status`)을 담는 자리가 있다(격자 G-4).
    이 타입은 엔티티가 든 값을 옮길 뿐이라 그 사실이 여기서 바뀌지 않는다 — 저장값과
    표시값을 가르는 것은 저장소 쪽 별건이다.
    """

    id: UUID  # 허브 uuid7
    store_id: UUID | None = None  # 소속 매장. 공장 등록만 된 허브는 None
    name: str  # 표시 이름. 등록 전에는 MAC 이 그대로 이름이다
    mac_address: str  # 전역 유일(`uq_hubs_mac_address`). MQTT 토픽이 이 값을 쓴다
    firmware_version: str | None = None  # 하트비트가 실어 온다. 받기 전이면 None
    ip_address: str | None = None  # 마지막으로 보고한 주소
    status: DeviceStatus  # 표시용 판정이 담길 수 있다(위 NOTE)
    node_count: int = 0  # 소속 노드 수. 목록 조회가 채운다(위 NOTE)
    last_seen_at: datetime | None = None  # 마지막 하트비트. 없으면 한 번도 안 붙은 허브
    created_at: datetime  # 공장 등록 시각
    updated_at: datetime  # 마지막 수정 시각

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
