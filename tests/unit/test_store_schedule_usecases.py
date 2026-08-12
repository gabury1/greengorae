"""매장 스케줄 조회·저장 유즈케이스가 무엇을 반환하는지 재는 그물.

이 파일이 생긴 이유 — 이 두 유즈케이스에는 단위 그물이 **하나도 없었다**.
있는 것은 API 레벨 통합 테스트뿐인데, 거기서는 도메인 값객체(`StoreSchedule`)를 그대로
흘려도 `StoreScheduleResult` 로 옮겨 담아도 **같은 JSON 이 나온다**(필드가 같다).
실측: `StoreScheduleResult.of` 호출을 걷어도 전체 스위트 1702 passed 로 그린이었다.

그래서 여기서는 응답 본문이 아니라 **반환 타입**을 잰다 — 경계에서 값객체가 밖으로
새지 않는다는 것이 `Usecase.md` §7 이 요구하는 바이고, JSON 이 같다는 사실이 그것을
가려 버리기 때문이다.
"""

from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.common.error import AppException, StoreErrorCode
from app.core.application.store.schedule.get_store_schedule_usecase import GetStoreScheduleUsecase
from app.core.application.store.schedule.save_store_schedule_usecase import SaveStoreScheduleUsecase
from app.core.application.store.schedule.result.store_schedule_result import StoreScheduleResult
from app.core.domain.models.store.values.schedule import (
    OperatingHourGroup,
    OperatingSchedule,
    SpecialDay,
    StoreSchedule,
    TemperatureSchedule,
)

STORE_ID = "018ff6f2-7b4a-7000-8d84-54c93f5b8a68"
NOW = datetime(2026, 8, 4, 3, 0, tzinfo=timezone.utc)


def schedule_with(special_days: list[SpecialDay] | None = None) -> StoreSchedule:
    return StoreSchedule(
        operating=OperatingSchedule(
            hours=[OperatingHourGroup(days=[1, 2, 3, 4, 5], open="10:00", close="22:00")],
            special_days=special_days or [],
            closed_on_holidays=True,
        ),
        temperature=TemperatureSchedule(default_c=24.0),
    )


class FakeStoreQueries:
    def __init__(self, schedule: StoreSchedule | None):
        self.schedule = schedule
        self.calls = []

    def get_schedule(self, store_id: str):
        self.calls.append(store_id)
        return self.schedule


class FakeStoreRepository:
    """`update` 가 콜백을 받아 매장을 바꾸고 그 매장을 돌려주는 정본 U 슬롯을 흉내 낸다."""

    def __init__(self, schedule: StoreSchedule):
        self.store = SimpleNamespace(schedule=schedule)
        self.store.change_schedule = self._change_schedule
        self.mutated_to: StoreSchedule | None = None

    def _change_schedule(self, schedule: StoreSchedule, *, now: datetime):
        self.mutated_to = schedule
        self.store.schedule = schedule

    def update(self, store_id, mutate):
        mutate(self.store)
        return self.store


def test_get_returns_result_not_the_value_object():
    """조회가 도메인 값객체를 그대로 흘리지 않는다."""
    queries = FakeStoreQueries(schedule_with())
    usecase = GetStoreScheduleUsecase(queries)

    result = usecase.execute(store_id=STORE_ID)

    assert queries.calls == [STORE_ID]
    assert isinstance(result, StoreScheduleResult)
    assert not isinstance(result, StoreSchedule)
    assert result.operating.hours[0].days == [1, 2, 3, 4, 5]
    assert result.operating.closed_on_holidays is True
    assert result.temperature.default_c == 24.0


def test_get_raises_when_store_does_not_exist():
    queries = FakeStoreQueries(None)
    usecase = GetStoreScheduleUsecase(queries)

    with pytest.raises(AppException) as exc_info:
        usecase.execute(store_id=STORE_ID)

    assert exc_info.value.error_code == StoreErrorCode.STORE_NOT_FOUND


def test_get_returns_special_days_as_stored_including_past():
    """조회가 저장된 것을 그대로 답한다 — 지난 날짜를 걸러내지 않는다.

    전에는 `strip_past_special_days` 로 과거를 걷어서 냈다. 그러면 조회가 저장값과 다른
    것을 답하고, 화면에서 "왜 안 보이지"가 생긴다. 걷은 근거 셋(제어 영향·JSONB 비대·
    화면 노이즈)이 실측에서 전부 무너져 2026-08-04 에 지웠다 — 이 테스트가 그 결정을 잡는다.
    """
    past = SpecialDay(date="2026-07-01", kind="closed", label="지난 휴무")
    future = SpecialDay(date="2026-12-25", kind="closed", label="성탄절")
    queries = FakeStoreQueries(schedule_with([past, future]))
    usecase = GetStoreScheduleUsecase(queries)

    result = usecase.execute(store_id=STORE_ID)

    assert [sd.date for sd in result.operating.special_days] == ["2026-07-01", "2026-12-25"]


def test_save_returns_result_not_the_value_object():
    """저장도 같은 응답 모양을 낸다 — 저장된 값객체를 그대로 흘리지 않는다."""
    repository = FakeStoreRepository(schedule_with())
    usecase = SaveStoreScheduleUsecase(repository, clock=lambda: NOW)

    result = usecase.execute(store_id=uuid4(), schedule=schedule_with())

    assert isinstance(result, StoreScheduleResult)
    assert not isinstance(result, StoreSchedule)
    assert result.operating.hours[0].open == "10:00"


def test_save_writes_special_days_as_sent_including_past():
    """보낸 것을 그대로 저장한다 — 지난 날짜를 서버가 지우지 않는다.

    전에는 저장 전에 과거를 걷었다. 사용자가 명시해 보낸 것을 조용히 삭제하는 모양이라
    같은 판에서 함께 지웠다(위 조회 테스트의 근거와 같다).
    """
    past = SpecialDay(date="2026-07-01", kind="closed")
    future = SpecialDay(date="2026-12-25", kind="closed")
    repository = FakeStoreRepository(schedule_with())
    usecase = SaveStoreScheduleUsecase(repository, clock=lambda: NOW)

    result = usecase.execute(store_id=uuid4(), schedule=schedule_with([past, future]))

    assert repository.mutated_to is not None
    assert [sd.date for sd in repository.mutated_to.operating.special_days] == [
        "2026-07-01",
        "2026-12-25",
    ]
    assert [sd.date for sd in result.operating.special_days] == ["2026-07-01", "2026-12-25"]
