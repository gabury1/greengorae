#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Domain · Model   [폴더: domain/models]
# 왜 이 레이어인가: 센서 측정값·기기 상태·날씨 관측을 표현하는 순수 값객체(엔티티)만 정의한다.
#   메서드·비즈니스 규칙·I/O 없이 필드 스키마와 타입만 선언 — DB·MQTT·HTTP를 갈아끼워도 안 바뀌는
#   "무엇을 재고 무엇을 저장하는가"라는 사업 개념의 핵. 어떤 어댑터/유스케이스도 이 모양에 의존한다.
# 의존 규칙: domain은 안쪽 끝 — 아무것도 import하지 않아야 한다(ports·application·adapters·프레임워크 금지).
# 경계 점검: ⚠️ 대체로 준수하나 pydantic에 의존한다(reading.py:1 `from pydantic import BaseModel`).
#   stdlib(datetime/decimal/typing/uuid)만이라면 100% 순수지만, pydantic은 검증·직렬화를 제공하는 외부
#   프레임워크다. 실질 위험은 낮고(순수 데이터 셰이프 용도) 이 코드베이스의 관용으로 볼 수 있으나,
#   엄밀히는 도메인이 프레임워크를 아는 상태다. 완전 순수를 원하면 @dataclass로 뒤집어 pydantic 의존을 제거.
#═══════════════════════════════════════════════════════
"""도메인 값객체: 시계열 관측·기기 상태 로그의 스키마 정의.

목적: 시스템이 수집·저장하는 원시 측정 데이터를 타입 안전한 순수 모델로 표현한다.
핵심 책임: SensorReading(노드 온습도), DeviceStatusLog(기기 텔레메트리), WeatherReading(외기 관측)의
    필드 계약을 고정한다. 비즈니스 규칙·판정·부작용은 갖지 않는다(그건 Service/Use Case의 몫).
주요 협력자: 아웃바운드 어댑터가 DB/센서 페이로드를 이 모델로 매핑하고, 유스케이스·서비스가
    이 값을 읽어 제어 판단에 쓴다. 이 파일 자신은 누구도 import하지 않는다(도메인 안쪽 끝).
"""

from pydantic import BaseModel
from datetime import datetime
from decimal import Decimal
from typing import Optional
from uuid import UUID


class SensorReading(BaseModel):
    id: UUID
    node_id: UUID
    temperature: Decimal
    # temperature는 float가 아닌 Decimal — 온도 임계 비교/누적에서 부동소수 오차를 배제하려는 의도.
    humidity: Optional[Decimal] = None
    extra: Optional[dict] = None  # 센서별 비정형 부가필드를 스키마 변경 없이 담는 확장 슬롯.
    measured_at: datetime  # 실제 측정 시각(디바이스 기준). created_at(서버 적재 시각)과 구분 — 지연 보정에 필요.
    created_at: datetime


class DeviceStatusLog(BaseModel):
    id: UUID
    device_type: str
    device_id: UUID
    battery_level: Optional[int] = None  # 상시전원 기기(허브 등)는 배터리 개념 없음 → Optional.
    rssi: int
    uptime_seconds: int
    free_heap: Optional[int] = None
    is_online: bool
    recorded_at: datetime
    created_at: datetime


class WeatherReading(BaseModel):
    id: UUID
    region: str
    temperature: Decimal
    humidity: Optional[Decimal] = None
    extra: Optional[dict] = None
    source: str  # 어느 외기 공급원에서 온 값인지 출처 표기 — 다중 소스 신뢰도 판단용.
    measured_at: datetime
    created_at: datetime
