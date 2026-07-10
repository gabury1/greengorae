from abc import ABC, abstractmethod
from typing import Optional


class RuleControlStateRepository(ABC):
    """규칙 기반 자동제어 매장별 상태(JSON) 로드/저장 계약.

    상태 형태(dict):
      {
        "aircons": {aircon_id: {"mode","setpoint","fan","since","sent_at"}},
        "kitchen": {"phase": "IDLE|COOLING|VENTING", "vent_started": iso|null}
      }
    controller_state(W행렬)와 별개의 경량 테이블 rule_control_state(store_id PK) 사용.
    """

    @abstractmethod
    def load(self, store_id: str) -> Optional[dict]: ...

    @abstractmethod
    def save(self, store_id: str, state: dict) -> None: ...
