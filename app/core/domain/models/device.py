#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Domain · Model   [폴더: domain/models]
# 왜 이 레이어인가: 매장 냉방 제어의 물리 자산(에어컨·허브·노드)을 표현하는 순수 엔티티/값객체를
#   정의만 한다. I/O·DB·MQTT·유스케이스 조율 로직이 전혀 없고, 필드와 기본값·불변 개념만 담는다.
#   프레임워크(FastAPI/SQLAlchemy)를 갈아끼워도 바뀌지 않는 '장비'라는 사업 개념의 핵이라 도메인 모델.
# 의존 규칙: domain은 안쪽 끝 — 바깥(ports/application/adapters)을 절대 import하지 않는다. 화살표는 모두 이 레이어로 들어온다.
# 경계 점검: ✅ 인프라·어댑터·포트 import 0. stdlib(datetime/decimal/typing/uuid) + pydantic(직렬화/검증용 데이터 모델링
#   라이브러리, I/O 아님)만 사용 — DB세션·HTTP클라이언트·MQTT 등 구체 인프라를 참조하지 않아 도메인 순수성 유지.
#═══════════════════════════════════════════════════════
"""냉방 제어 대상 물리 자산의 도메인 모델.

핵심 책임:
  - Aircon: 매장에 설치된 에어컨 유닛(브랜드/프로토콜/정격출력 등 제어에 필요한 식별·사양 정보).
  - Hub:    현장 게이트웨이. 소속 노드들을 물고 서버와 통신하는 물리 허브.
  - Node:   센서/액추에이터 단위. 특정 에어컨·허브에 매여 존별 온도 제어의 말단이 된다.
  - SensorReport: 노드가 올린 계측치의 정규화된 표현. from_mqtt_payload로 펌웨어
    원시 payload(소문자 node_type 등)를 서버 도메인 표현으로 흡수한다.
  - Command: 에어컨으로 나갈 단일 명령. build_ir_command 팩토리에 '펌웨어 IR 계약'
    (bool/uint 타입·temp clamp·mode/fan enum 매핑)이라는 도메인 규칙을 한 곳에 고정한다.
  - CommandEnvelope: 허브 단위로 여러 Command를 묶는 전송 단위.

협력자: 순수 데이터 값객체와 그에 붙은 도메인 규칙. Application 유스케이스·Outbound 어댑터(리포지토리)와
        인바운드 어댑터(MQTT 수신)가 이 타입을 생성·조회·전달하는 공용 계약으로 소비한다. 방향은 항상 바깥→안.
"""
from pydantic import BaseModel
from datetime import datetime, timezone
from decimal import Decimal
from enum import StrEnum
from typing import ClassVar, Optional
from uuid import UUID


class NodeType(StrEnum):
    """노드 종류 값객체. 값은 DB CHECK 제약(ck_nodes_node_type)과 1:1 —
    센서/IR '슬롯' 규칙이 문자열 리터럴로 저장소·유스케이스에 흩어지지 않게
    여기 한 곳에 못박는다. str 하위형이라 기존 raw str 소비자와 그대로 호환된다.
    """
    SENSOR_NODE = "SENSOR_NODE"
    IR_NODE = "IR_NODE"


class DeviceStatus(StrEnum):
    """허브·노드 공용 상태 값객체. 값은 DB CHECK(ck_hubs_status·ck_nodes_status)와 1:1.
    PROVISIONING(연결 전) → ONLINE(수신 중) ↔ OFFLINE(임계 초과). str 하위형이라
    `status == "ONLINE"` 같은 기존 비교·직렬화가 무변경으로 성립한다.
    """
    ONLINE = "ONLINE"
    OFFLINE = "OFFLINE"
    PROVISIONING = "PROVISIONING"


class AirconStatus(StrEnum):
    """에어컨 상태 값객체. 값은 DB CHECK(ck_aircons_status)와 1:1. 허브·노드의
    ONLINE/OFFLINE 계보와 어휘가 다른 별개 개념(가동/비가동/점검)이라 분리한다.
    """
    ACTIVE = "ACTIVE"
    INACTIVE = "INACTIVE"
    MAINTENANCE = "MAINTENANCE"


class Aircon(BaseModel):
    # ── 대시보드 PATCH 가변필드 정책 (단일 진실원) ──────────────────────────
    # 부분수정으로 바꿀 수 있는 필드 화이트리스트. DTO(요청 스키마 검증)와
    # repo.update_aircon(SET 컬럼)이 각자 리터럴로 갖던 목록을 도메인 한 곳으로 모은다.
    MUTABLE_FIELDS: ClassVar[tuple[str, ...]] = ("name", "brand", "model", "install_location")
    # 그중 값 비우기(null)를 금지하는 필드 — 나머지(model/install_location)만 clear 허용.
    NON_CLEARABLE_FIELDS: ClassVar[tuple[str, ...]] = ("name", "brand")

    id: UUID
    store_id: UUID
    name: str
    brand: str
    protocol: str
    model: Optional[str] = None
    rated_kw: Optional[Decimal] = None  # 정격 냉방출력(kW). 금전 정밀도가 아니라도 반올림 오차 회피 위해 Decimal
    install_location: Optional[str] = None
    # 신규 에어컨 초기 상태의 단일 진실원 — insert_aircon(어댑터)이 이 default를 참조한다.
    status: AirconStatus = AirconStatus.ACTIVE  # 신규 에어컨은 바로 가동 대상 — 기본 ACTIVE
    created_at: datetime
    updated_at: datetime


class Hub(BaseModel):
    id: UUID
    store_id: Optional[UUID] = None  # 프로비저닝 단계엔 매장 미배정 가능 → Optional
    name: str
    mac_address: str
    firmware_version: Optional[str] = None
    ip_address: Optional[str] = None
    status: DeviceStatus = DeviceStatus.PROVISIONING  # 등록 직후엔 아직 매장/노드 미확정 상태로 출발
    node_count: int = 0  # 소속 노드 수 — 목록 조회 시 채워진다 (BE6)
    last_seen_at: Optional[datetime] = None  # 미접속 허브는 None으로 온라인 판정 기준이 됨
    created_at: datetime
    updated_at: datetime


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
        filtered = {k: v for k, v in data.items() if k in cls.model_fields and k not in ("hub_id", "timestamp")}
        if "node_type" in filtered:
            # 소문자 원시값 → 정규화. 매핑에 없으면 원본 유지(뒤단 검증이 걸러내도록).
            filtered["node_type"] = _NODE_TYPE_MAP.get(filtered["node_type"], filtered["node_type"])
        return cls(
            hub_id=hub_id,
            timestamp=datetime.now(timezone.utc),  # 수신 시각을 서버 UTC로 확정(노드 시계 불신)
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
        # (TG-140 버그의 핵: 문자열을 그대로 두면 펌웨어에서 falsy=OFF로 씹힘)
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
