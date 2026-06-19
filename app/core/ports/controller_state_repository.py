from abc import ABC, abstractmethod
from typing import Optional

from greengorae_control import ControllerState


class ControllerStateRepository(ABC):
    """매장별 ControllerState 로드/저장 계약. (구현: 메모리 / Postgres)"""

    @abstractmethod
    def load(self, store_id: str) -> Optional[ControllerState]: ...

    @abstractmethod
    def save(self, store_id: str, state: ControllerState) -> None: ...
