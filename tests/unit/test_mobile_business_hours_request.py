"""BusinessHoursRequest(인바운드 DTO)에 대한 두 가지 검사.

1. DTO 자체의 스키마 검증 — 요일 키 누락·미정의 키 거부.
2. seam — 그 DTO 인스턴스가 UpdateStoreBusinessHoursUsecase를 실제로 관통하는지.
   라우터는 `request.weekly`/`request.overrides`(= pydantic 모델)를 그대로 넘기고,
   유스케이스가 그것을 JSON 모양으로 덤프해 값객체에 넣는다(`_plain`). DTO 의 `date` 는
   `datetime.date` 라 덤프 없이 넘기면 값객체가 문자열이 아니라며 거절한다.
   유스케이스 단위 테스트(test_mobile_business_hours.py)는 dict로만 부르니 그 덤프
   분기를 못 덮는다 — **그 분기를 덮는 건 이 파일의 seam 테스트가 유일하다.**

이 파일이 application 계층 밖의 DTO를 import하는 것은 위 두 대상이 모두 DTO이기 때문이다.
"""

from datetime import datetime, timezone
from typing import Callable
from uuid import UUID

import pytest
from pydantic import ValidationError

from app.core.adapters.inbound.dto.mobile_request import BusinessHoursOverrideRequest, BusinessHoursRequest
from app.core.application.auth import MobileSession
from app.core.application.store import UpdateStoreBusinessHoursUsecase
from app.core.domain.models.store.store import Store
from app.core.domain.models.store.values.business_hours import BusinessHours

WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def full_weekly() -> dict:
    return {day: {"open": "09:00", "close": "22:00"} for day in WEEKDAYS}


@pytest.mark.parametrize(
    "weekly",
    [
        {key: value for key, value in full_weekly().items() if key != "sun"},
        {**full_weekly(), "holiday": None},
    ],
)
def test_mobile_business_hours_request_rejects_missing_or_extra_weekday_keys(weekly):
    with pytest.raises(ValidationError):
        BusinessHoursRequest(weekly=weekly, overrides=[])


class FakeStoreRepository:
    """정본 U 슬롯만 채운 fake — 콜백을 엔티티에 먹이고 그 엔티티를 돌려준다."""

    def __init__(self, store: Store):
        self.store = store
        self.calls: list[UUID] = []

    def update(self, store_id: UUID, mutate: Callable[[Store], None]) -> Store:
        self.calls.append(store_id)
        mutate(self.store)
        return self.store


def test_business_hours_request_models_normalize_through_usecase():
    """DTO 모델을 그대로 넘겨도(= 라우터가 하는 그대로) 정규화가 성립한다."""
    request = BusinessHoursRequest(
        weekly={**full_weekly(), "sun": None},
        overrides=[
            {"date": "2026-09-25", "open": "12:00", "close": "18:00"},
            {"date": "2026-09-24", "closed": True, "reason": "holiday"},
        ],
    )
    repo = FakeStoreRepository(
        Store.register(
            name="테스트 매장",
            address="",
            store_type="한식",
            now=datetime(2026, 8, 1, 0, 0, tzinfo=timezone.utc),
        )
    )
    usecase = UpdateStoreBusinessHoursUsecase(repo)
    session = MobileSession(
        member_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a67",
        store_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a68",
        store_role="owner",
    )

    usecase.execute(session=session, weekly=request.weekly, overrides=request.overrides)

    assert repo.calls == [UUID(session.store_id)]
    assert repo.store.business_hours == BusinessHours.model_validate(
        {
            "weekly": {
                "mon": {"open": "09:00", "close": "22:00"},
                "tue": {"open": "09:00", "close": "22:00"},
                "wed": {"open": "09:00", "close": "22:00"},
                "thu": {"open": "09:00", "close": "22:00"},
                "fri": {"open": "09:00", "close": "22:00"},
                "sat": {"open": "09:00", "close": "22:00"},
                "sun": None,
            },
            "overrides": [
                {"date": "2026-09-24", "closed": True, "reason": "holiday"},
                {"date": "2026-09-25", "open": "12:00", "close": "18:00"},
            ],
        }
    )


def test_business_hours_override_accepts_special_hours_without_closed_flag():
    """`closed` 를 안 주면 None 이다 — 특별 영업시간과 휴무를 가르는 값이라 기본을 안 채운다."""
    override = BusinessHoursOverrideRequest(
        date="2026-09-25",
        open="12:00",
        close="18:00",
    )

    assert override.closed is None
    assert override.open == "12:00"
    assert override.close == "18:00"


def test_business_hours_request_uses_independent_override_lists():
    """인스턴스마다 `overrides` 가 따로다 — 가변 기본값을 공유하면 한 요청의 추가가 다음 요청에 샌다."""
    weekly = {
        "mon": {"open": "09:00", "close": "22:00"},
        "tue": {"open": "09:00", "close": "22:00"},
        "wed": {"open": "09:00", "close": "22:00"},
        "thu": {"open": "09:00", "close": "22:00"},
        "fri": {"open": "09:00", "close": "22:00"},
        "sat": {"open": "10:00", "close": "22:00"},
        "sun": None,
    }
    first = BusinessHoursRequest(weekly=weekly)
    second = BusinessHoursRequest(weekly=weekly)

    first.overrides.append(BusinessHoursOverrideRequest(date="2026-09-24", closed=True))

    assert len(first.overrides) == 1
    assert second.overrides == []
