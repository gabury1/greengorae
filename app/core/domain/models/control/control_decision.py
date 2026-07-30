"""제어 도메인 엔티티 — ControlDecision.

목적: tempio 에어컨 제어의 상태·이력을 표현하는 순수 엔티티/값객체를 정의한다.
핵심 책임: 제어 판단(ControlDecision)의 데이터 형태와 기본값을 고정한다.
협력자: 이 모델들은 application 유스케이스와 outbound 어댑터(DB/MQTT)가 주고받는
    계약 데이터로 쓰인다 — 단, 이 파일 자신은 그들을 import하지 않는다(의존 역전).
"""

from pydantic import BaseModel, ConfigDict
from datetime import datetime
from decimal import Decimal
from typing import Optional
from uuid import UUID


class ControlDecision(BaseModel):
    # 둘 다 pydantic 기본이 off다. 끄면 기본값과 대입이 검증을 건너뛴다.
    # 지금은 판단이 확정된 뒤 안 바뀌는 이력이라 대입 경로가 없지만, 켜 두는 쪽이
    # 다른 엔티티와 같은 계약이다 — 나중에 대입이 생겨도 검증이 따라온다.
    model_config = ConfigDict(validate_default=True, validate_assignment=True)

    id: UUID
    store_id: UUID
    aircon_id: UUID
    policy_id: UUID
    cycle_at: datetime
    input_indoor_temp: Decimal
    # 실외/습도는 센서 미가용 매장이 있어 Optional — 판단은 실내온도만으로도 성립.
    input_outdoor_temp: Optional[Decimal] = None
    input_humidity: Optional[Decimal] = None
    target_temp: Decimal
    decided_action: str
    # 송풍/정지처럼 온도가 무의미한 액션이 있어 결정온도는 Optional.
    decided_temp: Optional[Decimal] = None
    reasoning: dict  # 판단 근거 스냅샷(자유형 dict) — 사후 감사/디버깅용.
    command_issued: bool = False  # 판단이 실제 명령 발행으로 이어졌는지 표시.
    created_at: datetime
