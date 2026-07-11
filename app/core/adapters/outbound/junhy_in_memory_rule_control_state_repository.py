from typing import Optional

from app.core.ports.junhy_rule_control_state_repository import RuleControlStateRepository


class InMemoryRuleControlStateRepository(RuleControlStateRepository):
    """프로세스 메모리 보관 (기본·테스트용). 재시작 시 소실."""

    def __init__(self) -> None:
        self._states: dict[str, dict] = {}

    def load(self, store_id: str) -> Optional[dict]:
        return self._states.get(str(store_id))

    def save(self, store_id: str, state: dict) -> None:
        self._states[str(store_id)] = state
