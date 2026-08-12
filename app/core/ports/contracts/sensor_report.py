"""ports · Contract — 노드 계측치 수신 계약(SensorReport).

MQTT로 들어온 노드 계측 보고를 코어가 받아들이는 형태로 규정한다. from_mqtt_payload가
펌웨어 원시 payload를 이 형태로 흡수하는 신뢰경계이기도 하다 — 소문자 node_type 정규화,
정의된 필드만 통과, hub_id/timestamp는 서버가 주입. 저장·집계·판정은 하지 않는다.

- 계측 필드는 전부 Optional이다: 노드 종류마다 올리는 항목이 다르고 결측도 정상이다.
- from_mqtt_payload는 방어선이다. 펌웨어가 hub_id나 timestamp를 payload에 실어 보내도
  무시하고 서버 값으로 덮는다(노드 시계·자기신고 hub_id 불신).
- node_type은 str 경계라 매핑에 없는 원시값은 원본 그대로 흘러간다 — 최종 판정은
  뒤단(DB CHECK)이 한다.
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
        """MQTT로 들어온 원시 payload를 SensorReport로 흡수한다.

        Raises:
            pydantic.ValidationError: data에 node_id 또는 node_type이 없으면(둘 다
                필수 필드) 발생한다. 인바운드 어댑터(mqtt_subscriber)는 이 예외를
                메시지 단위로 흡수해 ERROR 로그로 남기고 구독 루프를 죽이지 않는다.
        """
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
