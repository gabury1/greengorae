"""규칙 기반 자동제어 v1이 core 밖에 요구하는 인터페이스.

스펙 §9(상태 저장)·§6(fresh 2회 관측)·§2(정책 전제조건).
"""
from abc import ABC, abstractmethod
from typing import Optional

from app.core.domain.models.control import ControlPolicy
from app.core.domain.models.rule_control import StoreRuleControlState, ZoneObservation


class RuleControlStateRepository(ABC):
    """rule_control_state 1매장 1행 upsert 저장소."""

    @abstractmethod
    def load(self, store_id: str) -> Optional[StoreRuleControlState]:
        """매장 상태 로드. 없으면 None (콜드스타트)."""
        ...

    @abstractmethod
    def save(self, store_id: str, state: StoreRuleControlState) -> None:
        """매장 상태 upsert (단일 행 갱신)."""
        ...


class ZoneReadingRepository(ABC):
    """존 센서 최근 관측 조회 — fresh 2회 판정용."""

    @abstractmethod
    def get_recent_observations(
        self, node_ids: list[str], per_node: int = 2
    ) -> dict[str, list[ZoneObservation]]:
        """SENSOR_NODE별 최근 관측 per_node개(최신순).

        반환 dict의 키는 요청한 node_id(str). 관측 없는 노드는 키 자체가 없을 수 있다.
        measured_at은 timezone-aware로 반환한다.
        """
        ...


class StorePolicyRepository(ABC):
    """매장 store-level ACTIVE 제어 정책 조회 — L/M/H·deadband·parameters 정본."""

    @abstractmethod
    def get_active_store_policy(self, store_id: str) -> Optional[ControlPolicy]:
        """store_id의 aircon_id IS NULL + status=ACTIVE 정책 1건. 없으면 None."""
        ...
