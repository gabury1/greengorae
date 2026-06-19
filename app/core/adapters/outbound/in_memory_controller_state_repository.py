from typing import Optional

from greengorae_control import ControllerState

from app.core.ports.controller_state_repository import ControllerStateRepository


class InMemoryControllerStateRepository(ControllerStateRepository):
    """Phase 1A: 프로세스 메모리 보관. 재시작 시 소실(의도). Phase 1B에서 Postgres로 교체."""

    def __init__(self) -> None:
        self._states: dict[str, ControllerState] = {}

    def load(self, store_id: str) -> Optional[ControllerState]:
        return self._states.get(store_id)

    def save(self, store_id: str, state: ControllerState) -> None:
        self._states[store_id] = state
