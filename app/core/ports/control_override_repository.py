"""ControlOverrideRepository 포트 — control_overrides 테이블 CRUD + 상태전이 계약."""
from abc import ABC, abstractmethod
from datetime import datetime
from typing import Optional

from app.core.domain.models.schedule import ControlOverride


class ControlOverrideRepository(ABC):
    """매장별 오버라이드 CRUD 및 축 유니크 불변식 유지 계약.

    구현체: PostgresControlOverrideRepository.
    """

    @abstractmethod
    def get_by_id(self, override_id: str) -> Optional[ControlOverride]:
        """ID로 단건 조회. 없으면 None."""
        ...

    @abstractmethod
    def list_by_store_and_statuses(
        self,
        store_id: str,
        statuses: list[str],
    ) -> list[ControlOverride]:
        """store_id + status 목록 필터 조회. statuses=[] → 전체."""
        ...

    @abstractmethod
    def list_active_by_kinds(
        self,
        store_id: str,
        kinds: list[str],
    ) -> list[ControlOverride]:
        """store_id의 status='active' 오버라이드 중 kind가 kinds 안에 있는 것만 반환."""
        ...

    @abstractmethod
    def cancel(self, override_id: str) -> Optional[ControlOverride]:
        """단건을 status='cancelled'로 전이. 없으면 None."""
        ...

    @abstractmethod
    def mark_done(self, override_id: str) -> Optional[ControlOverride]:
        """단건을 status='done'으로 전이 (졸업 등 정상 완료). 없으면 None."""
        ...

    @abstractmethod
    def create_cancelling_axis(
        self,
        override: ControlOverride,
        axis_kinds: list[str],
    ) -> ControlOverride:
        """원자적 생성:
        1. axis_kinds 중 status='active'인 오버라이드를 'cancelled'로 전이 (축 유니크 보장).
        2. override를 INSERT.
        3. effective_from <= now(UTC)이면 즉시 status='active'로 전이.

        axis_kinds=[] → 취소 없이 INSERT만 (probe 생성 등).
        """
        ...

    @abstractmethod
    def transition_due_overrides(
        self,
        store_id: str,
        now: datetime,
    ) -> tuple[list[ControlOverride], list[ControlOverride]]:
        """tick마다 호출 — 만기된 상태전이를 단일 트랜잭션에서 원자적으로 실행.

        전이 규칙:
          · scheduled & effective_from <= now → active  (예약 발화)
          · active & effective_until is not None & effective_until <= now → done  (만료)

        Returns:
          (effective_active, newly_activated)
          effective_active: 전이 후 status='active'인 전체 목록
          newly_activated:  이 tick에 scheduled→active로 새로 전이된 것들만 (진입엣지 판정용)
        """
        ...
