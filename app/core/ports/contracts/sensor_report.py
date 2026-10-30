"""ports · Contract — 노드 계측치 수신 계약(SensorReport)."""

import logging
from datetime import datetime, timedelta, timezone
from typing import ClassVar, Optional

from pydantic import BaseModel

from app.core.domain.models.device.enums.node_type import NodeType

logger = logging.getLogger(__name__)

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

    # 허브가 보낸 `captured_at` 을 믿는 범위. 기준 시각(수신 시각)과 이보다 더 벌어지면 허브
    # 시계가 틀렸거나 꾸민 값으로 보고 기준 시각을 쓴다(판 문서 `2단계 — 저장 워커` W12).
    CAPTURED_AT_TOLERANCE: ClassVar[timedelta] = timedelta(minutes=1)

    @classmethod
    def from_mqtt_payload(
        cls, hub_id: str, data: dict, *, received_at: datetime | None = None
    ) -> "SensorReport":
        """MQTT로 들어온 원시 payload를 SensorReport로 흡수한다.

        측정 시각(`timestamp`)의 기준은 `received_at` 이다 — 수신 워커가 받은 시각이라 같은
        보고가 큐에서 다시 와도 값이 같다(W1). 안 주면 지금 서버 시각이다(앱 안 옛 구독기).
        허브와 노드는 지금 시각을 안 보낸다. 허브가 NTP 로 맞춘 `captured_at`(UTC epoch
        밀리초)을 보내고 기준과 1분 안이면 그 값을 쓴다(W12).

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
        if received_at is None:
            received_at = datetime.now(timezone.utc)  # 수신 시각을 서버 UTC로 확정(노드 시계 불신)
        measured_at = cls._measured_at(hub_id, data.get("captured_at"), received_at)
        return cls(
            hub_id=hub_id,
            timestamp=measured_at,
            **filtered,
        )

    @classmethod
    def _measured_at(cls, hub_id: str, captured_at: object, received_at: datetime) -> datetime:
        """허브가 보낸 시각을 쓸 수 있으면 그 값, 아니면 수신 시각."""
        if captured_at is None:
            return received_at

        # 정수 밀리초만 받는다. 음수 · 참거짓(int 의 하위 타입)은 1970년 근처라 아래 1분 검사에서 걸린다.
        if isinstance(captured_at, int):
            try:
                captured = datetime.fromtimestamp(captured_at / 1000, tz=timezone.utc)
            except (OverflowError, OSError, ValueError):
                # 날짜로 못 바꾸는 크기다. 보고를 버리지 않고 아래에서 수신 시각을 쓴다.
                captured = None
            if captured is not None and abs(captured - received_at) <= cls.CAPTURED_AT_TOLERANCE:
                return captured

        logger.info(
            "허브가 보낸 측정 시각을 못 믿어 수신 시각을 쓴다",
            extra={
                "_obs": {
                    "event": "sensor_captured_at_rejected",
                    "log_group": "telemetry",
                    "payload": {
                        "hub_id": hub_id,
                        "captured_at": captured_at,
                        "received_at": received_at.isoformat(),
                    },
                }
            },
        )
        return received_at
