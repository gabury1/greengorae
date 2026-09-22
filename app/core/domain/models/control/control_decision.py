"""domain · Entity — 제어 판단."""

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
    # 판단 근거 스냅샷(자유형 dict) — 사후 감사/디버깅용. **도메인이 안을 안 깐다**(키를 읽는
    # 코드가 0) 이라 Vo 로 세우지 않는다 — Entity.md §2 의 예외.
    reasoning: dict
    command_issued: bool = False  # 판단이 실제 명령 발행으로 이어졌는지 표시.
    created_at: datetime
