"""냉방 제어 대상 물리 자산의 도메인 모델 — Node.

핵심 책임:
  - Node:   센서/액추에이터 단위. 특정 에어컨·허브에 매여 존별 온도 제어의 말단이 된다.

⚠️ **에어컨 하나에 살아있는 노드는 타입별 하나다.** 저장 제약
`uq_nodes_active_aircon_type`(부분 UNIQUE — `aircon_id is not null and status in
('ONLINE','PROVISIONING')`)이 그것을 강제한다. 여러 행에 걸친 규칙이라 한 인스턴스로는
판정할 수 없고, 경쟁 조건이라 DB 가 지는 것이 맞다.
다만 **앱 어디에도 이 규칙이 서술돼 있지 않아** 위반이 그대로 500 으로 나가고 있었다
(격자 G-2) — 지금은 저장소가 `AIRCON_NODE_SLOT_TAKEN` 으로 번역한다.

협력자: 순수 데이터 값객체와 그에 붙은 도메인 규칙. Application 유스케이스·Outbound 어댑터(리포지토리)와
        인바운드 어댑터(MQTT 수신)가 이 타입을 생성·조회·전달하는 공용 계약으로 소비한다. 방향은 항상 바깥→안.
"""

from pydantic import BaseModel
from datetime import datetime
from typing import Optional
from uuid import UUID

from app.core.domain.models.device.enums.device_status import DeviceStatus
from app.core.domain.models.device.enums.node_type import NodeType


class Node(BaseModel):
    id: UUID
    aircon_id: Optional[UUID] = None  # 아직 에어컨에 매핑 안 된 노드 허용 → Optional
    hub_id: UUID
    name: Optional[str] = None
    mac_address: str
    node_type: NodeType
    firmware_version: str
    install_location: Optional[str] = None
    install_note: Optional[str] = None
    setpoint_offset: float = 0.0  # TG-159: 존(센서)별 목표온도 오프셋(℃). base setpoint에 가산. 기본 0=무회귀
    status: DeviceStatus = DeviceStatus.PROVISIONING  # Hub와 동일하게 등록 초기 상태
    last_seen_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime
