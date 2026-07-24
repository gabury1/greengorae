"""qp/probe/제어 스케줄러 삭제 전후로 변하지 않아야 하는 계약을 고정하는 회귀 테스트.

qp 삭제 작업문서(§6-5) 대상:
- override CRUD(off/on/setpoint)는 probe 삭제와 무관하게 정상 동작한다.
- kind="probe" 요청은 DTO 레벨에서는 받아지지만(422 아님), 유스케이스에서 410 Gone으로
  거절된다. HACK: 대시보드 전격 수정 전까지 임시 다리 — FE가 열분석 버튼을 제거하면
  이 probe 410 처리 전부 삭제하고 kind Literal도 off/on/setpoint로 되돌릴 것.
- GET 상당 유스케이스(GetControlStatusUsecase)는 phase="controlling"을 반환한다
  (probe/자동제어 삭제 이후 다른 값이 존재하지 않음).
- app.common.container 모듈은 greengorae 등 삭제 대상 심볼 없이 임포트된다(smoke).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

import pytest

from app.common.error import AppException, DashboardErrorCode
from app.core.adapters.inbound.dto.dashboard_request import CreateOverrideRequest
from app.core.application.control.get_control_status_usecase import GetControlStatusUsecase
from app.core.application.control.manage_override_usecase import ManageOverrideUsecase
from app.core.domain.models.control.values.control_override import ControlOverride
from app.core.domain.models.store.values.schedule import (
    OperatingHourGroup,
    OperatingSchedule,
    StoreSchedule,
    TemperatureSchedule,
)


class FakeOverrideRepository:
    def __init__(self) -> None:
        self._by_id: dict[str, ControlOverride] = {}
        self._next_id = 1

    def list_active_by_kinds(
        self,
        store_id: str,
        kinds: list[str],
    ) -> list[ControlOverride]:
        return [
            o
            for o in self._by_id.values()
            if o.store_id == store_id and o.status == "active" and o.kind in kinds
        ]

    def list_by_store_and_statuses(
        self,
        store_id: str,
        statuses: list[str],
    ) -> list[ControlOverride]:
        return [
            o
            for o in self._by_id.values()
            if o.store_id == store_id and (not statuses or o.status in statuses)
        ]

    def cancel(self, override_id: str) -> Optional[ControlOverride]:
        existing = self._by_id.get(override_id)
        if existing is None:
            return None
        updated = existing.model_copy(update={"status": "cancelled"})
        self._by_id[override_id] = updated
        return updated

    def get_by_id(self, override_id: str) -> Optional[ControlOverride]:
        return self._by_id.get(override_id)

    def create_cancelling_axis(
        self,
        override: ControlOverride,
        axis_kinds: list[str],
    ) -> ControlOverride:
        for existing_id, existing in list(self._by_id.items()):
            if (
                existing.store_id == override.store_id
                and existing.status == "active"
                and existing.kind in axis_kinds
            ):
                self._by_id[existing_id] = existing.model_copy(update={"status": "cancelled"})

        new_id = f"override-{self._next_id}"
        self._next_id += 1
        status = "active" if override.effective_from <= datetime.now(timezone.utc) else "scheduled"
        created = override.model_copy(update={"id": new_id, "status": status})
        self._by_id[new_id] = created
        return created


class FakeSensorRepo:
    def __init__(
        self,
        schedule: StoreSchedule | None = None,
        zones: list[dict] | None = None,
    ):
        self._schedule = schedule
        self._zones = zones or []

    def get_store_schedule(self, store_id: str):
        return self._schedule

    def get_store_zone_temperatures(self, store_id: str) -> list[dict]:
        return self._zones


def _always_open_schedule() -> StoreSchedule:
    return StoreSchedule(
        operating=OperatingSchedule(
            hours=[
                OperatingHourGroup(
                    days=[1, 2, 3, 4, 5, 6, 7],
                    open="00:00",
                    close="24:00",
                )
            ],
        ),
        temperature=TemperatureSchedule(default_c=24.0),
    )


def _manage_override_usecase(sensor_repo: FakeSensorRepo) -> ManageOverrideUsecase:
    return ManageOverrideUsecase(
        override_repo=FakeOverrideRepository(),
        store_repository=sensor_repo,
    )


def test_off_override_create_activates_immediately():
    usecase = _manage_override_usecase(FakeSensorRepo())
    created = usecase.create("store-1", kind="off")
    assert created.kind == "off"
    assert created.status == "active"
    assert created.effective_until is None


def test_on_override_cancels_active_off_on_same_axis():
    override_repo = FakeOverrideRepository()
    usecase = ManageOverrideUsecase(
        override_repo=override_repo,
        store_repository=FakeSensorRepo(),
    )
    off = usecase.create("store-1", kind="off")
    assert off.status == "active"

    on = usecase.create("store-1", kind="on")
    assert on.status == "active"

    refreshed_off = override_repo.get_by_id(off.id)
    assert refreshed_off is not None
    assert refreshed_off.status == "cancelled"


def test_setpoint_override_create_succeeds_during_business_hours():
    usecase = _manage_override_usecase(FakeSensorRepo(schedule=_always_open_schedule()))
    created = usecase.create(
        "store-1",
        kind="setpoint",
        payload={"target_temp_c": 22.0},
    )
    assert created.kind == "setpoint"
    assert created.payload == {"target_temp_c": 22.0}
    assert created.effective_until is not None


def test_override_list_and_cancel_roundtrip():
    override_repo = FakeOverrideRepository()
    usecase = ManageOverrideUsecase(
        override_repo=override_repo,
        store_repository=FakeSensorRepo(),
    )
    created = usecase.create("store-1", kind="off")

    listed = usecase.list_overrides("store-1", [])
    assert [o.id for o in listed] == [created.id]

    cancelled = usecase.cancel("store-1", created.id)
    assert cancelled.status == "cancelled"


def test_get_control_status_returns_controlling_phase_when_no_state_saved():
    usecase = GetControlStatusUsecase(
        override_repo=FakeOverrideRepository(),
        zone_repository=FakeSensorRepo(zones=[{"name": "zone-1", "temp": 24.0}]),
    )
    result = usecase.execute("store-1")
    assert result.phase == "controlling"
    assert result.active_overrides == []
    assert result.scheduled_overrides == []
    assert result.zones == [{"name": "zone-1", "temp": 24.0}]


def test_create_override_request_accepts_probe_kind_at_dto_level():
    """HACK: DTO는 kind="probe"를 여전히 받아준다(422 방지) — 유스케이스가 410으로 거절한다."""
    req = CreateOverrideRequest(kind="probe")
    assert req.kind == "probe"


def test_manage_override_usecase_rejects_probe_kind_with_410():
    """HACK: probe 요청은 유스케이스 진입점에서 410 Gone + OVERRIDE_PROBE_DISCONTINUED로 거절된다.

    대시보드 열분석 버튼이 아직 probe override를 발행하므로, FE 전격 수정 전까지
    422 대신 410로 "열분석 종료됨"을 명확히 알리는 임시 다리.
    """
    usecase = _manage_override_usecase(FakeSensorRepo())
    with pytest.raises(AppException) as exc_info:
        usecase.create("store-1", kind="probe")
    assert exc_info.value.error_code == DashboardErrorCode.OVERRIDE_PROBE_DISCONTINUED
    assert exc_info.value.status == 410


def test_container_module_imports_without_greengorae_errors():
    """app.common.container 임포트 자체가 ImportError 없이 성공해야 한다(smoke).

    qp 삭제 완료 후에도(커밋 5~7) 이 임포트는 계속 성공해야 하며,
    greengorae_control 심볼이 남아있지 않은지는 §9 grep 검증이 별도로 커버한다.
    """
    import app.common.container  # noqa: F401
