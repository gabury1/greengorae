"""도메인 값객체: 센서 시계열 관측의 스키마 정의.

목적: 시스템이 수집·저장하는 원시 측정 데이터를 타입 안전한 순수 모델로 표현한다.
핵심 책임: SensorReading(노드 온습도)의 필드 계약을 고정한다. 비즈니스 규칙·판정·
    부작용은 갖지 않는다(그건 Service/Use Case의 몫).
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
    measured_at: (
        datetime  # 실제 측정 시각(디바이스 기준). created_at(서버 적재 시각)과 구분 — 지연 보정에 필요.
    )
    created_at: datetime
