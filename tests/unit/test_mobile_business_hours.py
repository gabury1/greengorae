from datetime import datetime, timezone
from typing import Callable
from uuid import UUID

import pytest

from app.common.error import AppException, MobileErrorCode, StoreErrorCode
from app.core.application.auth import MobileSession
from app.core.application.store.settings.result.business_hours_result import BusinessHoursResult
from app.core.application.store import UpdateStoreBusinessHoursUsecase
from app.core.domain.models.store.store import Store
from app.core.domain.models.store.values.business_hours import BusinessHours
from app.core.domain.models.store.values.schedule import StoreSchedule


class FakeStoreRepository:
    """정본 U 슬롯(`StoreRepository.update`)만 채운 fake.

    실물과 같은 모양으로 움직인다 — **엔티티에 콜백을 먹이고 그 엔티티를 돌려준다.**
    dict 를 그대로 되돌려주던 구 `update_store_business_hours` fake 는 콜백이 실제로
    엔티티를 바꾸는지를 재지 못했다.

    `store=None` 이면 실물처럼 `StoreErrorCode.STORE_NOT_FOUND` 를 올린다(구 계약은
    `None` 반환이었고, 이제 부재는 예외다).
    """

    def __init__(self, store: Store | None):
        self.store = store
        self.calls: list[UUID] = []

    def update(self, store_id: UUID, mutate: Callable[[Store], None]) -> Store:
        self.calls.append(store_id)
        if self.store is None:
            raise AppException(StoreErrorCode.STORE_NOT_FOUND)
        mutate(self.store)
        return self.store


def make_store() -> Store:
    """영업시간이 아직 없는 매장. **제어 스케줄은 이미 들어 있다.**

    NOTE `schedule` 을 기본값(`StoreSchedule()`)으로 두면 아래 "schedule 은 안 건드린다"
    검사가 공허해진다 — 덮어써도 같은 값이라 통과한다. 뮤테이션으로 확인한 구멍이다.
    """
    store = Store.register(
        name="테스트 매장",
        address="",
        store_type="한식",
        now=datetime(2026, 8, 1, 0, 0, tzinfo=timezone.utc),
    )
    store.schedule = StoreSchedule.model_validate(
        {
            "operating": {"hours": [{"days": [1, 2, 3, 4, 5], "open": "09:00", "close": "22:00"}]},
            "temperature": {"default_c": 23.0},
        }
    )
    return store


def current_session() -> MobileSession:
    return MobileSession(
        member_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a67",
        store_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a68",
        store_role="owner",
    )


def valid_weekly() -> dict:
    return {
        "mon": {"open": "09:00", "close": "22:00"},
        "tue": {"open": "09:00", "close": "22:00"},
        "wed": {"open": "09:00", "close": "22:00"},
        "thu": {"open": "09:00", "close": "22:00"},
        "fri": {"open": "09:00", "close": "23:00"},
        "sat": {"open": "00:00", "close": "24:00"},
        "sun": None,
    }


def make_request(weekly: dict | None = None, overrides: list[dict] | None = None) -> dict:
    """execute(weekly=..., overrides=...) 로 펼칠 인자 dict.

    인바운드 DTO 대신 dict를 쓴다 — application 계층 테스트가 어댑터 스키마에 묶이지 않게.
    그래서 이 파일은 프로덕션이 타는 경로(라우터가 넘기는 pydantic 모델)를 덮지 않는다.
    DTO의 스키마 검증과 DTO→유스케이스 seam은
    tests/unit/test_mobile_business_hours_request.py가 맡는다.
    """
    return {
        "weekly": weekly if weekly is not None else valid_weekly(),
        "overrides": overrides if overrides is not None else [],
    }


def test_update_store_business_hours_normalizes_and_persists_store_scoped_hours():
    expected = {
        "weekly": valid_weekly(),
        "overrides": [
            {"date": "2026-09-24", "closed": True, "reason": "holiday"},
            {"date": "2026-09-25", "open": "12:00", "close": "18:00"},
        ],
    }
    now = datetime(2026, 8, 1, 3, 0, tzinfo=timezone.utc)
    repo = FakeStoreRepository(make_store())
    usecase = UpdateStoreBusinessHoursUsecase(repo, clock=lambda: now)

    result = usecase.execute(
        session=current_session(),
        **make_request(
            weekly={**valid_weekly(), "sun": {"open": None, "close": None}},
            overrides=[
                {"date": "2026-09-25", "open": "12:00", "close": "18:00"},
                {"date": "2026-09-24", "closed": True, "reason": "holiday"},
            ],
        ),
    )

    # 경계는 **UUID 로 넘어간다** — 세션이 든 `str` 을 유스케이스가 한 번 변환한다.
    assert repo.calls == [UUID(current_session().store_id)]
    # 정규화 결과가 **엔티티에** 실렸는지를 잰다(콜백이 실제로 도는지). 구 fake 는
    # 자기가 들고 있던 dict 를 그대로 돌려줬을 뿐이라 이걸 못 쟀다.
    assert repo.store.business_hours == BusinessHours.model_validate(expected)
    # `schedule` 은 안 건드린다 — 두 필드가 같은 개념의 두 벌이고 잇는 코드가 없다.
    # (`make_store` 가 기본값 아닌 스케줄을 심어 두므로 이 비교가 공허하지 않다.)
    assert repo.store.schedule == make_store().schedule
    assert repo.store.schedule != StoreSchedule()
    assert repo.store.updated_at == now
    # 저장된 것과 돌려주는 것이 같은 값이되 **타입이 다르다** — 유즈케이스는 값객체를
    # 그대로 흘리지 않고 `BusinessHoursResult` 로 옮겨 담는다(응답 봉투에 message 도 함께).
    assert result.business_hours == BusinessHoursResult.of(BusinessHours.model_validate(expected))
    assert result.message == "다음 자동제어 판단부터 반영됩니다"


@pytest.mark.parametrize(
    ("weekly", "reason"),
    [
        ({**valid_weekly(), "mon": {"open": "09:00"}}, "partial day"),
        ({**valid_weekly(), "mon": {"open": "24:00", "close": "24:00"}}, "open 24:00"),
        # 24 시는 자정 마감 한 점(`24:00`)만 특례다. 분이 붙으면 하루 밖의 시각이 되는데,
        # 파서가 24 시를 만나면 분을 안 보고 `24 * 60` 을 돌려주므로 이 줄이 없으면
        # `24:30` 이 그대로 저장된다 — 되읽는 쪽은 그 값을 시각으로 믿는다.
        ({**valid_weekly(), "mon": {"open": "09:00", "close": "24:30"}}, "close 24:30"),
        ({**valid_weekly(), "mon": {"open": "22:00", "close": "09:00"}}, "midnight crossing"),
        ({**valid_weekly(), "mon": {"open": "09:00", "close": "09:00"}}, "same open close"),
        ({**valid_weekly(), "mon": {"open": "09:60", "close": "22:00"}}, "bad minute"),
    ],
)
def test_update_store_business_hours_rejects_invalid_weekly_rules(weekly, reason):
    usecase = UpdateStoreBusinessHoursUsecase(FakeStoreRepository(None))

    with pytest.raises(AppException) as exc_info:
        usecase.execute(session=current_session(), **make_request(weekly=weekly))

    assert exc_info.value.error_code == MobileErrorCode.INVALID_MOBILE_BUSINESS_HOURS, reason


@pytest.mark.parametrize(
    "weekly",
    [
        {key: value for key, value in valid_weekly().items() if key != "sun"},
        {**valid_weekly(), "holiday": None},
    ],
)
def test_update_store_business_hours_rejects_missing_or_extra_weekday_keys(weekly):
    usecase = UpdateStoreBusinessHoursUsecase(FakeStoreRepository(None))

    with pytest.raises(AppException) as exc_info:
        usecase.execute(session=current_session(), **make_request(weekly=weekly))

    assert exc_info.value.error_code == MobileErrorCode.INVALID_MOBILE_BUSINESS_HOURS


def test_update_store_business_hours_allows_close_24_00_for_24_hour_operation():
    repo = FakeStoreRepository(make_store())
    usecase = UpdateStoreBusinessHoursUsecase(repo)

    result = usecase.execute(session=current_session(), **make_request())

    assert result.business_hours.weekly.sat is not None
    assert (result.business_hours.weekly.sat.open, result.business_hours.weekly.sat.close) == (
        "00:00",
        "24:00",
    )


def test_update_store_business_hours_rejects_duplicate_override_dates():
    usecase = UpdateStoreBusinessHoursUsecase(FakeStoreRepository(None))

    with pytest.raises(AppException) as exc_info:
        usecase.execute(
            session=current_session(),
            **make_request(
                overrides=[
                    {"date": "2026-09-24", "closed": True},
                    {"date": "2026-09-24", "open": "12:00", "close": "18:00"},
                ],
            ),
        )

    assert exc_info.value.error_code == MobileErrorCode.INVALID_MOBILE_BUSINESS_HOURS


@pytest.mark.parametrize(
    "override",
    [
        {"date": "2026-09-24", "closed": True, "open": "12:00"},
        {"date": "2026-09-24", "closed": False, "open": "12:00"},
        {"date": "2026-09-24", "open": "18:00", "close": "12:00"},
    ],
)
def test_update_store_business_hours_rejects_invalid_overrides(override):
    usecase = UpdateStoreBusinessHoursUsecase(FakeStoreRepository(None))

    with pytest.raises(AppException) as exc_info:
        usecase.execute(session=current_session(), **make_request(overrides=[override]))

    assert exc_info.value.error_code == MobileErrorCode.INVALID_MOBILE_BUSINESS_HOURS


def test_update_store_business_hours_raises_when_store_settings_do_not_exist():
    """U 슬롯이 올린 `STORE_NOT_FOUND` 를 이 채널 코드로 **되번역**하는지.

    wire 계약이 `MOBILE_SETTINGS_NOT_FOUND` 라 리팩터가 그 코드를 바꾸면 안 된다
    (스냅샷 `tests/wire/__snapshots__/mobile_settings_not_found.json`).
    """
    usecase = UpdateStoreBusinessHoursUsecase(FakeStoreRepository(None))

    with pytest.raises(AppException) as exc_info:
        usecase.execute(session=current_session(), **make_request())

    assert exc_info.value.error_code == MobileErrorCode.MOBILE_SETTINGS_NOT_FOUND


def test_update_store_business_hours_lets_other_domain_errors_through_untranslated():
    """`STORE_NOT_FOUND` 만 되번역한다 — 다른 도메인 에러를 삼키면 원인이 사라진다.

    `except AppException` 으로 넓게 잡는 자리라, 되번역 조건이 사라지는 순간
    (예: `if` 를 지우는 변경) 여기가 먼저 빨개진다.
    """

    class _Exploding(FakeStoreRepository):
        def update(self, store_id, mutate):
            raise AppException(StoreErrorCode.STORE_STATUS_TRANSITION_FORBIDDEN)

    usecase = UpdateStoreBusinessHoursUsecase(_Exploding(make_store()))

    with pytest.raises(AppException) as exc_info:
        usecase.execute(session=current_session(), **make_request())

    assert exc_info.value.error_code == StoreErrorCode.STORE_STATUS_TRANSITION_FORBIDDEN
