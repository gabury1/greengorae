"""`SpecialDay` 가 생성 시점에 거절하는 표기의 단위 테스트.

이 검증들의 그물이 원래 `test_store_schedule.py`(매장 스케줄 판정 서비스의 테스트)에
얹혀 있었다. 그 서비스가 2026-08-25 에 호출부 0 으로 걷히면서 판정 케이스는 함께
사라졌지만, **값객체의 표기 규칙은 그대로 산다** — `values/schedule.py` 가
*"소비처가 0이라고 이 검증을 완화하지 마라"* 고 못 박아 둔 그 규칙이라, 그것을 재는
자리가 없으면 다음 사람이 완화해도 아무도 안 잡는다.

`SpecialDay` 만 여기 모은 이유는 형제 모델(`OperatingHourGroup`·`PeakPeriod`·
`OperatingSchedule`·`TemperatureSchedule`)의 규칙은 실 DB 로 라우터를 타는
`tests/integration/test_store_schedule_api_db.py` 가 이미 재고 있어서다. 거기서 안 재는
것이 **표기**(0채움 없는 날짜·`24:30` 같은 범위 밖 시각)이고, 그것이 이 파일이다.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core.domain.models.store.values.schedule import SpecialDay


def test_P1_special_custom_missing_open_close_raises_validation_error() -> None:
    """P1: special custom인데 open/close 누락 → ValidationError (P1-1 validator)."""
    with pytest.raises(ValidationError):
        SpecialDay(date="2026-07-25", kind="custom")  # open/close 없음


@pytest.mark.parametrize(
    "bad_date",
    [
        "2026-7-5",  # 0채움 누락 — date.isoformat()과 == 도 >= 도 안 맞음
        "20260705",  # 구분자 없는 기본표기
        "2026-13-05",  # 달력에 없는 달
        "2026-02-31",  # 달력에 없는 날
        "2026/07/05",
        "",
        "오늘",
    ],
)
def test_P3_special_day_rejects_malformed_date(bad_date: str) -> None:
    """P3: 규격 밖 date 문자열은 SpecialDay 생성 시점에 차단."""
    with pytest.raises(ValidationError):
        SpecialDay(date=bad_date, kind="closed")


def test_P4_special_day_accepts_well_formed_date() -> None:
    """P4: 0채움 YYYY-MM-DD는 통과 — 규격 안 값을 막지 않는다."""
    assert SpecialDay(date="2026-07-05", kind="closed").date == "2026-07-05"


@pytest.mark.parametrize(
    ("open_time", "close_time"),
    [
        ("12:00", "24:30"),  # 24:00 특례 밖 — 종전엔 통과 후 만료 시각 계산에서 500
        ("25:00", "26:00"),
        ("9:00", "18:00"),  # 0채움 누락
        ("18:00", "12:00"),  # 역전
        ("12:00", "12:00"),  # 길이 0 구간
    ],
)
def test_P5_special_day_rejects_malformed_times(open_time: str, close_time: str) -> None:
    """P5: special_day의 open/close도 형제 모델과 같은 겹(포맷 + 역전 금지)을 받는다."""
    with pytest.raises(ValidationError):
        SpecialDay(date="2026-07-05", kind="custom", open=open_time, close=close_time)


def test_P6_special_day_allows_24_00_close() -> None:
    """P6: '24:00' 마감 특례는 special_day에서도 유효(형제 모델과 동일 규약)."""
    special = SpecialDay(date="2026-07-05", kind="custom", open="10:00", close="24:00")
    assert special.close == "24:00"
