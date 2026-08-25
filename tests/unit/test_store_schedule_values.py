"""매장 스케줄 값객체가 생성 시점에 거절하는 것들의 단위 테스트.

이 검증들의 그물이 원래 `test_store_schedule.py`(매장 스케줄 판정 서비스의 테스트)에
얹혀 있었다. 그 서비스가 2026-08-25 에 호출부 0 으로 걷히면서 판정 케이스는 함께
사라졌지만, **값객체의 규칙은 그대로 산다** — `values/schedule.py` 가
*"소비처가 0이라고 이 검증을 완화하지 마라"* 고 못 박아 둔 그 규칙이라, 그것을 재는
자리가 없으면 다음 사람이 완화해도 아무도 안 잡는다.

여기 있는 것은 **실 DB 로 라우터를 타는 `tests/integration/test_store_schedule_api_db.py`
가 안 재는 것들**이다. 그 파일이 재는 것은 시각 역전(V2)·특정일 날짜 중복(V4)·
`kind=custom` 의 시각 누락(V5)이고, 안 재는 것이 셋이다.

- **표기** — 0채움 없는 날짜, `24:30` 같은 특례 밖 시각(`SpecialDay`).
- **`days` 의 1~7 범위** — 어디에도 그물이 없었다. 느슨해지면
  `OperatingSchedule.validate_no_day_overlap` 이 범위 밖 요일을 조용히 건너뛰어
  거절 대신 **잘못된 겹침 판정**이 나간다.
- **길이 0 구간(`open == close` · `start == end`)** — 통합이 재는 것은 역전뿐이라
  경계값인 동일은 두 모델 다 안 걸렸다.

`peaks` 겹침은 통합(V3)이 재지만 여기에도 둔다 — 그 규칙은 값객체 생성만으로 성립하고,
실 DB 가 없는 자리에서도 초록이 그것을 지켜야 한다.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core.domain.models.store.values.schedule import (
    OperatingHourGroup,
    PeakPeriod,
    SpecialDay,
    TemperatureSchedule,
)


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


def test_C6_out_of_range_days_raises_validation_error() -> None:
    """C6: days 에 범위 밖 값(-1, 0, 8)이 섞이면 `OperatingHourGroup` 생성 자체가 실패한다.

    범위 안 값이 함께 와도 거절이다 — 한 원소만 어겨도 그 그룹은 성립하지 않는다.
    조용히 통과시키면 `OperatingSchedule.validate_no_day_overlap` 이 그 원소를 건너뛰어,
    에러 대신 겹침을 못 본 판정이 저장된다.
    """
    with pytest.raises(ValidationError):
        OperatingHourGroup(
            days=[-1, 0, 1, 2, 3, 4, 5, 8],  # -1, 0, 8 범위 위반
            open="10:00",
            close="22:00",
        )


@pytest.mark.parametrize("day", [-1, 0, 8, 100])
def test_C6b_single_out_of_range_day_raises_validation_error(day: int) -> None:
    """C6b: 원소 하나짜리로도 경계를 못박는다 — 어느 값이 걸렸는지가 드러난다."""
    with pytest.raises(ValidationError):
        OperatingHourGroup(days=[day], open="10:00", close="22:00")


def test_C3_open_equals_close_raises_validation_error() -> None:
    """C3: `open == close` → 거절. 길이 0 구간은 영업시간으로 뜻이 없고 겹침 판정을 오염한다.

    통합이 재는 것은 역전(`22:00` > `10:00`)뿐이라, `>=` 를 `>` 로 늦춰도 그쪽은 초록이다.
    """
    with pytest.raises(ValidationError):
        OperatingHourGroup(days=[1, 2, 3, 4, 5], open="10:00", close="10:00")


def test_C3b_peak_start_equals_end_raises_validation_error() -> None:
    """C3b: 형제 모델도 같은 겹이다 — `PeakPeriod` 의 `start == end` 도 거절."""
    with pytest.raises(ValidationError):
        PeakPeriod(start="14:00", end="14:00", target_c=23.0)


def test_C4_overlapping_peaks_raises_validation_error() -> None:
    """C4: 피크 구간이 겹치면 *"지금 어느 target_c 냐"* 가 모호해지므로 생성에서 막는다."""
    with pytest.raises(ValidationError):
        TemperatureSchedule(
            default_c=24.0,
            peaks=[
                PeakPeriod(start="14:00", end="17:00", target_c=23.0),
                PeakPeriod(start="13:00", end="18:00", target_c=21.0),  # 겹침
            ],
        )
