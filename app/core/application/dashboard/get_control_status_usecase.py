"""GetControlStatusUsecase — GET /dashboard/stores/{store_id}/control.

현재 제어 상태를 반환한다:
- phase: ControllerState에서 조회 (없으면 'controlling' 기본값)
- activeOverrides: status='active' 중 effective_until이 이미 만료된 것 제외
- scheduledOverrides: status='scheduled'
- zones: 에어컨별 최신 온도
"""
from datetime import datetime, timezone

from app.core.domain.models.schedule import ControlOverride
from app.core.ports.control_override_repository import ControlOverrideRepository
from app.core.ports.controller_state_repository import ControllerStateRepository
from app.core.ports.repository import SensorRepository


def _not_expired(override: ControlOverride, now_utc: datetime) -> bool:
    """active 오버라이드 중 effective_until이 이미 지난 것(만료)을 걸러냄."""
    if override.effective_until is None:
        return True
    until = override.effective_until
    if until.tzinfo is None:
        until = until.replace(tzinfo=timezone.utc)
    return until > now_utc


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
        state_repo: ControllerStateRepository,
        sensor_repo: SensorRepository,
    ) -> None:
        self.override_repo = override_repo
        self.state_repo = state_repo
        self.sensor_repo = sensor_repo

    def execute(self, store_id: str) -> ControlStatusResult:
        state = self.state_repo.load(store_id)
        if state is None:
            phase = "controlling"
        else:
            phase = "probing" if state.phase.value == "probing" else "controlling"

        now_utc = datetime.now(timezone.utc)
        active_raw = self.override_repo.list_by_store_and_statuses(
            store_id, ["active"]
        )
        active_overrides = [o for o in active_raw if _not_expired(o, now_utc)]
        scheduled_overrides = self.override_repo.list_by_store_and_statuses(
            store_id, ["scheduled"]
        )
        zones = self.sensor_repo.get_store_zone_temperatures(store_id)

        return ControlStatusResult(
            phase=phase,
            active_overrides=active_overrides,
            scheduled_overrides=scheduled_overrides,
            zones=zones,
        )
