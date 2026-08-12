"""domain · Entity — 제어 판단.

에어컨 제어 한 사이클이 무엇을 보고 무엇을 정했는지 한 건. 식별자로 추적되지만 확정된
뒤로는 안 바뀌는 불변 이력이라 상태 전이 메서드가 없다 — 그래서 이 타입이 지는 것은
데이터 형태와 기본값뿐이고, "이 판단이 옳은가"는 여기서 판정하지 않는다.

- 입력 스냅샷(실내·실외·습도)과 결과(목표온도·결정 액션·결정온도)를 한 행에 함께 든다.
  사후 감사 때 "그때 무엇을 보고 그렇게 정했나"를 되짚을 수 있어야 하기 때문이다.
- 값 검증이 없다. 범위 규칙은 정책(`TemperatureRange`)이 지고, 이 타입은 확정된 판단을
  받아 적기만 한다.
- 이 파일은 유스케이스도 어댑터도 import 하지 않는다 — 주고받는 쪽이 이쪽을 본다.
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
    # 판단 근거 스냅샷(자유형 dict) — 사후 감사/디버깅용. **도메인이 안을 안 깐다**(키를 읽는
    # 코드가 0) 이라 Vo 로 세우지 않는다 — Entity.md §2 의 예외.
    reasoning: dict
    command_issued: bool = False  # 판단이 실제 명령 발행으로 이어졌는지 표시.
    created_at: datetime
