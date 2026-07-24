"""GetControlStatusUsecase — GET /dashboard/stores/{store_id}/control.

현재 제어 상태를 반환한다:
- phase: 항상 'controlling' 고정 (probe/자동제어 삭제 이후 다른 값이 존재하지 않음)
- activeOverrides: status='active' 중 domain.store_schedule._filter_active_overrides
  판정(effective_from 이전/effective_until 만료/effective_until 없는 setpoint) 제외
- scheduledOverrides: status='scheduled'
- zones: 에어컨별 최신 온도
"""

from datetime import datetime, timezone

from app.core.domain.models.control.values.control_override import ControlOverride
from app.core.domain.services.store_schedule_service import _filter_active_overrides
from app.core.ports.repositories.control_override_repository import ControlOverrideRepository
from app.core.ports.repositories.control_zone_repository import ControlZoneRepository


class ControlStatusResult:
    """GetControlStatusUsecase 반환값 (DTO 매핑 전 중간 구조체)."""

    def __init__(
        self,
        phase: str,
        active_overrides: list[ControlOverride],
        scheduled_overrides: list[ControlOverride],
        zones: list[dict],
    ) -> None:
        self.phase = phase
        self.active_overrides = active_overrides
        self.scheduled_overrides = scheduled_overrides
        self.zones = zones


class GetControlStatusUsecase:
    def __init__(
        self,
        override_repo: ControlOverrideRepository,
        zone_repository: ControlZoneRepository,
    ) -> None:
        self.override_repo = override_repo
        self.zone_repository = zone_repository

    def execute(self, store_id: str) -> ControlStatusResult:
        phase = "controlling"

        now_utc = datetime.now(timezone.utc)
        active_raw = self.override_repo.list_by_store_and_statuses(store_id, ["active"])
        active_overrides = _filter_active_overrides(active_raw, now_utc)
        scheduled_overrides = self.override_repo.list_by_store_and_statuses(store_id, ["scheduled"])
        zones = self.zone_repository.get_store_zone_temperatures(store_id)

        return ControlStatusResult(
            phase=phase,
            active_overrides=active_overrides,
            scheduled_overrides=scheduled_overrides,
            zones=zones,
        )
