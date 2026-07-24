"""냉방 제어 대상 물리 자산의 도메인 모델 — SensorReport.

핵심 책임:
  - SensorReport: 노드가 올린 계측치의 정규화된 표현. from_mqtt_payload로 펌웨어
    원시 payload(소문자 node_type 등)를 서버 도메인 표현으로 흡수한다.

협력자: 순수 데이터 값객체와 그에 붙은 도메인 규칙. Application 유스케이스·Outbound 어댑터(리포지토리)와
        인바운드 어댑터(MQTT 수신)가 이 타입을 생성·조회·전달하는 공용 계약으로 소비한다. 방향은 항상 바깥→안.
"""

from pydantic import BaseModel
from datetime import datetime, timezone
from typing import Optional

from app.core.domain.models.device.enums.node_type import NodeType


# 실펌웨어(ble_data.cpp)가 소문자로 전송하는 node_type → 정규 NodeType으로 흡수.
# 값은 NodeType(=DB CHECK 대문자)이지만 SensorReport.node_type이 str 경계라
# 매핑에 없는 원시값은 원본 유지되어 뒤단(DB CHECK) 검증에 넘어간다.
_NODE_TYPE_MAP: dict[str, str] = {
    "sensor": NodeType.SENSOR_NODE,
    "ir": NodeType.IR_NODE,
}


class SensorReport(BaseModel):
    hub_id: str
    node_id: str
    node_type: str
    temperature: Optional[float] = None
    humidity: Optional[float] = None
    lux: Optional[float] = None
    battery_voltage: Optional[float] = None
    ble_rssi: Optional[int] = None
    wifi_rssi: Optional[int] = None
    free_heap: Optional[int] = None
    uptime_ms: Optional[int] = None
    # 노드 계측 메타 — seq: 노드 광고 순번(wake마다 +1, uint8), 서버가 갭으로 수신률 계산
    seq: Optional[int] = None
    # reset_anomaly: 노드 비정상 리셋/브라운아웃 의심 플래그
    reset_anomaly: Optional[bool] = None
    timestamp: Optional[datetime] = None

    @classmethod
    def from_mqtt_payload(cls, hub_id: str, data: dict) -> "SensorReport":
        # 신뢰경계 방어: 모델에 정의된 필드만 통과시키고 hub_id/timestamp는 서버가 주입 →
        # 펌웨어가 임의 키/스푸핑한 hub_id·timestamp를 payload로 밀어넣어도 무시된다.
        filtered = {
            k: v for k, v in data.items() if k in cls.model_fields and k not in ("hub_id", "timestamp")
        }
        if "node_type" in filtered:
            # 소문자 원시값 → 정규화. 매핑에 없으면 원본 유지(뒤단 검증이 걸러내도록).
            filtered["node_type"] = _NODE_TYPE_MAP.get(filtered["node_type"], filtered["node_type"])
        return cls(
            hub_id=hub_id,
            timestamp=datetime.now(timezone.utc),  # 수신 시각을 서버 UTC로 확정(노드 시계 불신)
            **filtered,
        )
