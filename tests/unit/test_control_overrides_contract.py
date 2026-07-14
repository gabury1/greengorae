"""qp/probe/제어 스케줄러 삭제 전후로 변하지 않아야 하는 계약을 고정하는 회귀 테스트.

qp 삭제 작업문서(§6-5) 대상:
- override CRUD(off/on/setpoint)는 probe 삭제와 무관하게 정상 동작한다.
- GET 상당 유스케이스(GetControlStatusUsecase)는 phase="controlling"을 반환한다
  (probing 트랙 삭제 이후에도 항상 참이어야 하는 값 — probing 저장값이 없으면 원래도 controlling).
- app.common.container 모듈은 greengorae 등 삭제 대상 심볼 없이 임포트된다(smoke).

주의: 이 파일은 커밋 3~4에서 ManageOverrideUsecase/GetControlStatusUsecase 생성자 시그니처가
바뀌면(state_repo 파라미터 제거) 그 시점에 함께 갱신된다.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from app.core.adapters.inbound.dto.dashboard_request import CreateOverrideRequest
from app.core.application.dashboard.get_control_status_usecase import GetControlStatusUsecase
from app.core.application.dashboard.manage_override_usecase import ManageOverrideUsecase
from app.core.domain.models.schedule import (
    ControlOverride,
    OperatingHourGroup,
    OperatingSchedule,
    StoreSchedule,
    TemperatureSchedule,
)


class FakeControllerStateRepository:
    """probing 상태를 절대 갖지 않는 더미 — probe 삭제 이후 실제 구현이 사라질 자리."""

    def load(self, store_id: str):
        return None

    def save(self, store_id: str, state) -> None:  # pragma: no cover - 미사용
        raise AssertionError("save()는 이 계약 테스트에서 호출되지 않아야 한다")


class FakeOverrideRepository:
    def __init__(self) -> None:
        self._by_id: dict[str, ControlOverride] = {}
        self._next_id = 1

    def list_active_by_kinds(self, store_id: str, kinds: list[str]) -> list[ControlOverride]:
        return [
            o for o in self._by_id.values()
            if o.store_id == store_id and o.status == "active" and o.kind in kinds
        ]

    def list_by_store_and_statuses(self, store_id: str, statuses: list[str]) -> list[ControlOverride]:
        return [
            o for o in self._by_id.values()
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
        self, override: ControlOverride, axis_kinds: list[str]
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
        status = (
            "active"
            if override.effective_from <= datetime.now(timezone.utc)
            else "scheduled"
        )
        created = override.model_copy(update={"id": new_id, "status": status})
        self._by_id[new_id] = created
        return created


class FakeSensorRepo:
    def __init__(self, schedule: StoreSchedule | None = None, zones: list[dict] | None = None):
        self._schedule = schedule
        self._zones = zones or []

    def get_store_schedule(self, store_id: str):
        return self._schedule

    def get_store_zone_temperatures(self, store_id: str) -> list[dict]:
        return self._zones


def _always_open_schedule() -> StoreSchedule:
    return StoreSchedule(
        operating=OperatingSchedule(
            hours=[OperatingHourGroup(days=[1, 2, 3, 4, 5, 6, 7], open="00:00", close="24:00")],
        ),
        temperature=TemperatureSchedule(default_c=24.0),
    )


def _manage_override_usecase(sensor_repo: FakeSensorRepo) -> ManageOverrideUsecase:
    return ManageOverrideUsecase(
        override_repo=FakeOverrideRepository(),
        sensor_repo=sensor_repo,
        state_repo=FakeControllerStateRepository(),
    )


def test_off_override_create_activates_immediately():
    usecase = _manage_override_usecase(FakeSensorRepo())
    created = usecase.create("store-1", CreateOverrideRequest(kind="off"))
    assert created.kind == "off"
    assert created.status == "active"
    assert created.effective_until is None


def test_on_override_cancels_active_off_on_same_axis():
    override_repo = FakeOverrideRepository()
    usecase = ManageOverrideUsecase(
        override_repo=override_repo,
        sensor_repo=FakeSensorRepo(),
        state_repo=FakeControllerStateRepository(),
    )
    off = usecase.create("store-1", CreateOverrideRequest(kind="off"))
    assert off.status == "active"

    on = usecase.create("store-1", CreateOverrideRequest(kind="on"))
    assert on.status == "active"

    refreshed_off = override_repo.get_by_id(off.id)
    assert refreshed_off is not None
    assert refreshed_off.status == "cancelled"


def test_setpoint_override_create_succeeds_during_business_hours():
    usecase = _manage_override_usecase(FakeSensorRepo(schedule=_always_open_schedule()))
    created = usecase.create(
        "store-1",
        CreateOverrideRequest(kind="setpoint", payload={"target_temp_c": 22.0}),
    )
    assert created.kind == "setpoint"
    assert created.payload == {"target_temp_c": 22.0}
    assert created.effective_until is not None


def test_override_list_and_cancel_roundtrip():
    override_repo = FakeOverrideRepository()
    usecase = ManageOverrideUsecase(
        override_repo=override_repo,
        sensor_repo=FakeSensorRepo(),
        state_repo=FakeControllerStateRepository(),
    )
    created = usecase.create("store-1", CreateOverrideRequest(kind="off"))

    listed = usecase.list_overrides("store-1", [])
    assert [o.id for o in listed] == [created.id]

    cancelled = usecase.cancel("store-1", created.id)
    assert cancelled.status == "cancelled"


def test_get_control_status_returns_controlling_phase_when_no_state_saved():
    usecase = GetControlStatusUsecase(
        override_repo=FakeOverrideRepository(),
        state_repo=FakeControllerStateRepository(),
        sensor_repo=FakeSensorRepo(zones=[{"name": "zone-1", "temp": 24.0}]),
    )
    result = usecase.execute("store-1")
    assert result.phase == "controlling"
    assert result.active_overrides == []
    assert result.scheduled_overrides == []
    assert result.zones == [{"name": "zone-1", "temp": 24.0}]


def test_container_module_imports_without_greengorae_errors():
    """app.common.container 임포트 자체가 ImportError 없이 성공해야 한다(smoke).

    qp 삭제 완료 후에도(커밋 5~7) 이 임포트는 계속 성공해야 하며,
    greengorae_control 심볼이 남아있지 않은지는 §9 grep 검증이 별도로 커버한다.
    """
    import app.common.container  # noqa: F401
