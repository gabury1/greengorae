"""GetControlStatusUsecase 단위 테스트.

WHY 이 파일이 있는가: 「사용처 0 경로 정리」(작업 R, 2026-07-27)가 control_override
계열(도메인·포트·저장소·ManageOverrideUsecase)을 철거하며 GetControlStatusUsecase의
시그니처도 override_repo 없이 zone_repository만 받도록 줄었다. 원래 이 계약을 지키던
`tests/unit/test_control_overrides_contract.py`는 옛 시그니처(override_repo 포함)로
컴파일이 안 돼 파일째 삭제됐는데, 그 안에 있던 유일한 GetControlStatusUsecase.execute()
호출 테스트도 함께 사라졌다 — 남은 것은 wire 테스트(유스케이스를 스텁으로 완전히
갈아끼워 execute()를 안 탐)와 DB 없으면 skip되는 통합 테스트뿐이라, DB 없는 실행에서
이 유스케이스가 실제로 무엇을 반환하는지 아무도 검증하지 않았다. 이 파일은 새 계약
(override 필드 없음)에 맞춰 그 테스트를 축소 복원한다.
"""

from __future__ import annotations

from typing import Any

from app.core.application.control.get_control_status_usecase import GetControlStatusUsecase


class FakeControlZoneRepository:
    """ControlZoneRepository 포트의 인메모리 fake — 고정된 zone 목록만 돌려준다."""

    def __init__(self, zones: list[dict[str, Any]] | None = None) -> None:
        self._zones = zones or []

    def get_store_zone_temperatures(self, store_id: str) -> list[dict[str, Any]]:
        return self._zones


def test_get_control_status_returns_controlling_phase_when_no_state_saved():
    usecase = GetControlStatusUsecase(
        zone_repository=FakeControlZoneRepository(zones=[{"name": "zone-1", "temp": 24.0}]),
    )

    result = usecase.execute("store-1")

    assert result.phase == "controlling"
    assert result.zones == [{"name": "zone-1", "temp": 24.0}]
