"""application · Result — 노드 한 대가 응용을 떠나 채널로 나가는 모양."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.core.domain.models.device.enums.device_status import DeviceStatus
from app.core.domain.models.device.enums.node_type import NodeType
from app.core.domain.models.device.node import Node


class NodeDetailResult(BaseModel):
    """노드 한 대. 미배정 목록이 항목으로 싣는다.

    필드 이름이 외부 계약이다 — wire 스냅샷 `dashboard_list_unassigned_nodes` 가 박제한다.
    """

    model_config = ConfigDict(frozen=True)

    id: UUID
    aircon_id: UUID | None = None  # 미배정이면 None
    hub_id: UUID | None = None  # 배치가 없으면 None
    name: str | None = None
    mac_address: str  # 전역 유일(`uq_nodes_mac_address`). 명령의 target 이 이 값이다
    node_type: NodeType
    firmware_version: str
    install_location: str | None = None
    install_note: str | None = None
    setpoint_offset: float  # 존별 목표온도 오프셋(℃). base setpoint 에 가산
    status: DeviceStatus
    last_seen_at: datetime | None = None  # 없으면 한 번도 안 붙은 노드
    created_at: datetime
    updated_at: datetime

    @classmethod
    def of(cls, node: Node) -> "NodeDetailResult":
        """엔티티에서 화면 모양으로 옮긴다 — 필요한 것만 골라서."""
        return cls(
            id=node.id,
            aircon_id=node.aircon_id,
            hub_id=node.hub_id,
            name=node.name,
            mac_address=node.mac_address,
            node_type=node.node_type,
            firmware_version=node.firmware_version,
            install_location=node.install_location,
            install_note=node.install_note,
            setpoint_offset=node.setpoint_offset,
            status=node.status,
            last_seen_at=node.last_seen_at,
            created_at=node.created_at,
            updated_at=node.updated_at,
        )
