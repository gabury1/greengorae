"""도메인 데이터 모델 정의.

목적: 그린고래 에어컨 제어 서버가 다루는 두 가지 핵심 레코드의 형태를 고정한다.
핵심 책임:
  - SensorReportRecord: 허브/노드가 올린 센서 측정 스냅샷(온도·습도·조도·전압·통신품질 등).
    모든 계측값은 Optional — 노드 종류·펌웨어에 따라 일부 필드가 비어 올 수 있어서다.
  - CommandLog: 허브로 내려보내는 제어 명령의 발행/응답 이력(상태 머신용).
주요 협력자: 이 모델은 아무도 호출하지 않고, 어댑터(DB/MQTT)와 유스케이스가 이 형태로
  데이터를 주고받는 '계약 데이터'로만 소비된다. 자신은 어떤 포트/외부도 참조하지 않는다.
"""

from pydantic import BaseModel
from typing import Optional


class SensorReportRecord(BaseModel):
    id: int
    hub_id: str
    node_id: str
    node_type: str
    # 계측값 일괄 Optional: 노드 타입·펌웨어별로 지원 센서가 달라 누락 필드가 정상 케이스다.
    temperature: Optional[float] = None
    humidity: Optional[float] = None
    lux: Optional[float] = None
    battery_voltage: Optional[float] = None
    ble_rssi: Optional[int] = None
    wifi_rssi: Optional[int] = None
    free_heap: Optional[int] = None
    uptime_ms: Optional[int] = None
    timestamp: str


class CommandLog(BaseModel):
    # id/created_at/acked_at 이 Optional인 이유: DB 저장(id 채번) 전·ACK 수신 전에도
    # 동일 모델로 명령을 표현하기 위함 — 생명주기 초기 상태를 같은 타입으로 담는다.
    id: Optional[int] = None
    cmd_id: int
    hub_id: str
    target: str
    type: str
    payload: str = ""
    status: str = "pending"  # 명령 상태 머신의 시작값: pending→(전송/ack)로 전이
    created_at: Optional[str] = None
    acked_at: Optional[str] = None
