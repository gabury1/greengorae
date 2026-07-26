"""GetControlStatusUsecase — GET /dashboard/stores/{store_id}/control.

현재 제어 상태를 반환한다:
- phase: 항상 'controlling' 고정 (probe/자동제어 삭제 이후 다른 값이 존재하지 않음)
- zones: 에어컨별 최신 온도

WHY overrides가 없나: control_override 계열(도메인·포트·저장소·ManageOverrideUsecase)은
「사용처 0 경로 정리」(작업 R, 2026-07-27)로 철거됐다. 이 usecase가 오버라이드를
반환하던 것도 그 철거의 일부다 — FE 계약이 이 시점부터 바뀐다(활성/예약 오버라이드
필드가 응답에서 사라진다).
"""

from app.core.ports.repositories.control_zone_repository import ControlZoneRepository


class ControlStatusResult:
    """GetControlStatusUsecase 반환값 (DTO 매핑 전 중간 구조체)."""

    def __init__(
        self,
        phase: str,
        zones: list[dict],
    ) -> None:
        self.phase = phase
        self.zones = zones


class GetControlStatusUsecase:
    def __init__(
        self,
        zone_repository: ControlZoneRepository,
    ) -> None:
        self.zone_repository = zone_repository

    def execute(self, store_id: str) -> ControlStatusResult:
        phase = "controlling"
        zones = self.zone_repository.get_store_zone_temperatures(store_id)

        return ControlStatusResult(
            phase=phase,
            zones=zones,
        )
