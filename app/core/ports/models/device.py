from pydantic import BaseModel
from datetime import datetime, timezone
from typing import ClassVar, Optional


# 실펌웨어(ble_data.cpp)가 소문자로 전송하는 node_type → DB CHECK 제약 대문자로 정규화
_NODE_TYPE_MAP: dict[str, str] = {
    "sensor": "SENSOR_NODE",
    "ir": "IR_NODE",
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
        filtered = {k: v for k, v in data.items() if k in cls.model_fields and k not in ("hub_id", "timestamp")}
        if "node_type" in filtered:
            filtered["node_type"] = _NODE_TYPE_MAP.get(filtered["node_type"], filtered["node_type"])
        return cls(
            hub_id=hub_id,
            timestamp=datetime.now(timezone.utc),
            **filtered,
        )


class Command(BaseModel):
    target: str
    type: str
    payload: dict = {}
    cmd_id: int = 0

    # ── TG-140: IR 명령 페이로드 팩토리 ───────────────────────────────────────
    # 왜 존재하나: 예전엔 자동·수동 두 경로가 각자 {"power":"ON","mode":"COOL"}처럼
    # 문자열 dict를 손으로 조립했다. 하지만 펌웨어(IrSend)는 doc["power"]|false로 JSON
    # bool을, mode/fan은 uint(정수)를 기대한다. 문자열 "ON"은 bool이 아니라 falsy로
    # 취급돼 실펌웨어에서 모든 명령이 OFF로 씹혔다. 매핑을 이 팩토리 한 곳에만 모아
    # 계약(bool/uint)을 고정하고, 자동·수동 두 호출부가 반드시 이걸 경유하게 한다.

    # mode 문자열 → 펌웨어 uint 계약 (protocol.h:96). ★값 바뀌면 여기 + 펌웨어 동시 수정.
    _IR_MODE_MAP: ClassVar[dict[str, int]] = {
        "AUTO": 0,  # 자동
        "COOL": 1,  # 냉방
        "HEAT": 2,  # 난방
        "DRY": 3,   # 제습
        "FAN": 4,   # 송풍
    }
    # fan 문자열 → 펌웨어 uint 계약 (protocol.h:97). ★값 바뀌면 여기 + 펌웨어 동시 수정.
    # 키는 수동 usecase ALLOWED_FAN의 실제 값("MEDIUM")과 일치시킨다(오타/불일치 방지).
    _IR_FAN_MAP: ClassVar[dict[str, int]] = {
        "AUTO": 0,    # 자동
        "LOW": 1,     # 약풍
        "MEDIUM": 2,  # 중풍
        "HIGH": 3,    # 강풍
    }
    # 펌웨어 temp는 uint 16~30 (protocol.h:95). 범위 밖 값은 노드가 무시할 수 있어 clamp.
    _IR_TEMP_MIN: ClassVar[int] = 16
    _IR_TEMP_MAX: ClassVar[int] = 30

    @staticmethod
    def _coerce_bool(value) -> bool:
        # 자동 경로는 bool(on/off), 수동 경로는 "ON"/"OFF" 문자열을 준다 → 둘 다 bool로.
        if isinstance(value, str):
            return value.strip().upper() == "ON"
        return bool(value)

    @classmethod
    def build_ir_command(cls, target: str, *, power, temp=None, mode=None,
                         fan=None, swing=None) -> "Command":
        """IR 명령(IR_SEND) 1건을 펌웨어 계약대로 만든다.

        None으로 준 필드는 payload에서 생략한다(펌웨어에 기본값이 있음: doc["x"]|default).
        power만 필수 — 끄기는 power=False 하나로 표현된다.
        """
        # power는 펌웨어가 JSON bool로 읽는다(doc["power"]|false) → 문자열/불리언 뭐가 와도 bool.
        payload: dict = {"power": cls._coerce_bool(power)}
        if mode is not None:
            payload["mode"] = cls._IR_MODE_MAP[mode]   # 문자열 → uint (protocol.h:96)
        if temp is not None:
            # 소수 목표온도 → 정수(IR은 1℃ 격자) 후 16~30으로 clamp (protocol.h:95)
            payload["temp"] = max(cls._IR_TEMP_MIN,
                                  min(cls._IR_TEMP_MAX, int(round(float(temp)))))
        if fan is not None:
            payload["fan"] = cls._IR_FAN_MAP[fan]      # 문자열 → uint (protocol.h:97)
        if swing is not None:
            payload["swing"] = cls._coerce_bool(swing)  # 펌웨어 bool (doc["swing"]|false)
        return cls(target=target, type="IR_SEND", payload=payload)


class CommandEnvelope(BaseModel):
    hub_id: str
    commands: list[Command]
