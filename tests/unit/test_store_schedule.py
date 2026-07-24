"""resolve_schedule_state 단위 테스트.

케이스 A1~A15 (occupied), B1~B9 (setpoint), C1~C6 (깨진 입력), D1~D3 (타임존).
fixture: 월~금 10~22 / 토 11~20 / 일 정기 휴무, 피크 14~17 23℃, 기본 24℃,
         closed_on_holidays=True, 특별일 [7/17 closed, 7/20 custom 12~18].

신규 (보강 사이클, TG-148):
  - E1~E3  on/off override 단위 케이스 (_make_kind_override 활성화)
  - U1~U7  compute_setpoint_until 케이스 (기존 0건 → 7건)
  - F1~F2  미래 effective_from / 경계(from==now)
  - P1~P2  P2 추가 케이스 (validator, 24h 영업)
"""

import logging
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError

from app.core.domain.models.control.values.control_override import ControlOverride
from app.core.domain.models.store.values.schedule import (
    OperatingHourGroup,
    OperatingSchedule,
    PeakPeriod,
    SpecialDay,
    StoreSchedule,
    TemperatureSchedule,
)
from app.core.domain.services.store_schedule_service import (
    compute_setpoint_until,
    resolve_schedule_state,
    strip_past_special_days,
)

KST = ZoneInfo("Asia/Seoul")
UTC = timezone.utc


# ---------------------------------------------------------------------------
# 공통 fixture 헬퍼
# ---------------------------------------------------------------------------


def _make_schedule() -> StoreSchedule:
    """공통 fixture: 월~금 10~22 / 토 11~20 / 일 휴무, 피크 14~17 23도, 기본 24도,
    closed_on_holidays=True, 특별일 [7/17 closed, 7/20 custom 12~18]."""
    return StoreSchedule(
        operating=OperatingSchedule(
            hours=[
                OperatingHourGroup(days=[1, 2, 3, 4, 5], open="10:00", close="22:00"),
                OperatingHourGroup(days=[6], open="11:00", close="20:00"),
            ],
            special_days=[
                SpecialDay(date="2026-07-17", kind="closed", label="제헌절"),
                SpecialDay(date="2026-07-20", kind="custom", open="12:00", close="18:00"),
            ],
            closed_on_holidays=True,
        ),
        temperature=TemperatureSchedule(
            default_c=24.0,
            peaks=[
                PeakPeriod(start="14:00", end="17:00", target_c=23.0),
            ],
        ),
    )


def _make_multi_period_schedule() -> StoreSchedule:
    """브레이크타임 매장: 수요일 11:00-14:00 + 17:00-22:00 두 구간 (같은 요일 비겹침)."""
    return StoreSchedule(
        operating=OperatingSchedule(
            hours=[
                OperatingHourGroup(days=[3], open="11:00", close="14:00"),
                OperatingHourGroup(days=[3], open="17:00", close="22:00"),
            ],
        ),
        temperature=TemperatureSchedule(default_c=24.0),
    )


def _make_setpoint_override(
    target_c: float,
    effective_until: datetime,
    effective_from: datetime | None = None,
    status: str = "active",
) -> ControlOverride:
    return ControlOverride(
        id="setpoint-override",
        store_id="test-store",
        kind="setpoint",
        payload={"target_temp_c": target_c},
        effective_from=effective_from or datetime(2026, 1, 1, 0, 0, tzinfo=KST),
        effective_until=effective_until,
        status=status,
    )


def _make_kind_override(
    kind: str,
    *,
    effective_until: datetime | None = None,
    payload: dict | None = None,
    status: str = "active",
) -> ControlOverride:
    return ControlOverride(
        id=f"{kind}-override",
        store_id="test-store",
        kind=kind,
        payload=payload,
        effective_from=datetime(2026, 1, 1, 0, 0, tzinfo=KST),
        effective_until=effective_until,
        status=status,
    )


def _schedule_with_closed_on_holidays(value: bool) -> StoreSchedule:
    base = _make_schedule()
    return StoreSchedule(
        operating=OperatingSchedule(
            hours=list(base.operating.hours),
            special_days=list(base.operating.special_days),
            closed_on_holidays=value,
        ),
        temperature=base.temperature,
    )


def _schedule_with_extra_special_day(
    date: str,
    kind: str,
    open_time: str | None = None,
    close_time: str | None = None,
) -> StoreSchedule:
    base = _make_schedule()
    extra = SpecialDay(date=date, kind=kind, open=open_time, close=close_time)
    return StoreSchedule(
        operating=OperatingSchedule(
            hours=list(base.operating.hours),
            special_days=list(base.operating.special_days) + [extra],
            closed_on_holidays=True,
        ),
        temperature=base.temperature,
    )


# ---------------------------------------------------------------------------
# §1-A  occupied 판정 (A1~A15)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "now_kst, expected_occupied",
    [
        # A1 — 평일(수) 15:00 영업 중
        (datetime(2026, 7, 8, 15, 0, tzinfo=KST), True),
        # A2 — 평일(수) 09:59 영업 전
        (datetime(2026, 7, 8, 9, 59, tzinfo=KST), False),
        # A3 ⭐ — 평일(수) 10:00 정각: 반개구간 [open, close) → 경계 포함
        (datetime(2026, 7, 8, 10, 0, tzinfo=KST), True),
        # A4 ⭐ — 평일(수) 22:00 정각: close는 미포함
        (datetime(2026, 7, 8, 22, 0, tzinfo=KST), False),
        # A5 — 토(7/4) 10:30: 토는 11시 오픈
        (datetime(2026, 7, 4, 10, 30, tzinfo=KST), False),
        # A6 — 토(7/4) 11:00 정각: 토 오픈 경계 포함
        (datetime(2026, 7, 4, 11, 0, tzinfo=KST), True),
        # A7 — 일(7/5) 14:00: 정기 휴무 (operating.hours에 요일 부재)
        (datetime(2026, 7, 5, 14, 0, tzinfo=KST), False),
    ],
)
def test_A1_to_A7_occupied_standard(now_kst: datetime, expected_occupied: bool) -> None:
    schedule = _make_schedule()
    state = resolve_schedule_state(schedule, [], now_kst)
    assert state.occupied is expected_occupied


def test_A8_special_day_closed_beats_business_hours() -> None:
    """A8: 7/17 special_day closed → occupied=False (평소 금요일 영업 시간을 이김)."""
    schedule = _make_schedule()
    # 7/17 = 금요일(평일). 평소라면 14:00 → occupied=True.
    # special_day closed 가 먼저 적용 → occupied=False.
    now = datetime(2026, 7, 17, 14, 0, tzinfo=KST)
    state = resolve_schedule_state(schedule, [], now)
    assert state.occupied is False


def test_A9_special_day_custom_before_open() -> None:
    """A9: 7/20(월) 11:00 → special_day custom 12~18 범위 밖 (평소 오픈 전 단축)."""
    schedule = _make_schedule()
    # 7/20 = 월요일. 평소라면 10:00에 오픈이지만 special_day custom이 12~18로 재정의.
    now = datetime(2026, 7, 20, 11, 0, tzinfo=KST)
    state = resolve_schedule_state(schedule, [], now)
    assert state.occupied is False


def test_A10_special_day_custom_inside() -> None:
    """A10: 7/20(월) 13:00 → special_day custom 12~18 구간 안 → occupied=True."""
    schedule = _make_schedule()
    now = datetime(2026, 7, 20, 13, 0, tzinfo=KST)
    state = resolve_schedule_state(schedule, [], now)
    assert state.occupied is True


def test_A11_special_day_custom_after_close() -> None:
    """A11: 7/20(월) 19:00 → custom 12~18 구간 뒤 (평소라면 open) → occupied=False."""
    schedule = _make_schedule()
    now = datetime(2026, 7, 20, 19, 0, tzinfo=KST)
    state = resolve_schedule_state(schedule, [], now)
    assert state.occupied is False


def test_A12_closed_on_holidays_policy() -> None:
    """A12: 어린이날(2026-05-05, 화요일) + closed_on_holidays=True → occupied=False.

    평소(화요일 10~22)라면 14:00 → True 이나 공휴일 정책이 이김.
    """
    schedule = _make_schedule()  # closed_on_holidays=True
    now = datetime(2026, 5, 5, 14, 0, tzinfo=KST)
    state = resolve_schedule_state(schedule, [], now)
    assert state.occupied is False


def test_A13_special_day_beats_holiday_policy() -> None:
    """A13 ⭐: 어린이날(5/5)인데 special_day custom 10~22 등록 → 명시가 정책을 이김."""
    schedule = _schedule_with_extra_special_day(
        date="2026-05-05",
        kind="custom",
        open_time="10:00",
        close_time="22:00",
    )
    now = datetime(2026, 5, 5, 14, 0, tzinfo=KST)
    state = resolve_schedule_state(schedule, [], now)
    assert state.occupied is True  # special_day custom → 명시 우선


def test_A14_holiday_policy_off() -> None:
    """A14: 어린이날인데 closed_on_holidays=False → 정책 미적용 → 평소 영업시간 적용."""
    schedule = _schedule_with_closed_on_holidays(False)
    now = datetime(2026, 5, 5, 14, 0, tzinfo=KST)
    state = resolve_schedule_state(schedule, [], now)
    assert state.occupied is True  # 화요일 14:00 정상 영업 중


def test_A15_substitute_holiday_recognized() -> None:
    """A15: 2026-08-17 광복절 대체공휴일(월요일) + closed_on_holidays=True → False.

    holidays 패키지가 대체공휴일을 포함하는지 실검증.
    평소라면 월요일 14:00 → True.
    """
    schedule = _make_schedule()  # closed_on_holidays=True
    now = datetime(2026, 8, 17, 14, 0, tzinfo=KST)
    state = resolve_schedule_state(schedule, [], now)
    assert state.occupied is False


# ---------------------------------------------------------------------------
# §1-B  setpoint 판정 (B1~B9)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "now_kst, expected_setpoint",
    [
        # B1 — 기본 온도 (피크 밖)
        (datetime(2026, 7, 8, 11, 0, tzinfo=KST), 24.0),
        # B2 — 피크 구간 안 (14~17)
        (datetime(2026, 7, 8, 15, 0, tzinfo=KST), 23.0),
        # B3 ⭐ — 14:00 정각: 피크 시작 경계 포함 [start, end)
        (datetime(2026, 7, 8, 14, 0, tzinfo=KST), 23.0),
        # B4 ⭐ — 17:00 정각: 피크 끝 경계 미포함 → 기본 복귀
        (datetime(2026, 7, 8, 17, 0, tzinfo=KST), 24.0),
    ],
)
def test_B1_to_B4_setpoint_schedule(now_kst: datetime, expected_setpoint: float) -> None:
    schedule = _make_schedule()
    state = resolve_schedule_state(schedule, [], now_kst)
    assert state.occupied is True
    assert state.setpoint == expected_setpoint


def test_B5_setpoint_override_beats_peak() -> None:
    """B5: setpoint override 22.0 (expires 17:00), now=15:00 → 22.0 (override가 피크를 이김)."""
    schedule = _make_schedule()
    ov = _make_setpoint_override(
        22.0,
        effective_until=datetime(2026, 7, 8, 17, 0, tzinfo=KST),
    )
    now = datetime(2026, 7, 8, 15, 0, tzinfo=KST)
    state = resolve_schedule_state(schedule, [ov], now)
    assert state.setpoint == 22.0


def test_B6_setpoint_override_expired_at_boundary() -> None:
    """B6 ⭐: override expires 17:00, now=17:00 정각 → override 만료(반개구간) → 스케줄 복귀."""
    schedule = _make_schedule()
    ov = _make_setpoint_override(
        22.0,
        effective_until=datetime(2026, 7, 8, 17, 0, tzinfo=KST),
    )
    now = datetime(2026, 7, 8, 17, 0, tzinfo=KST)
    state = resolve_schedule_state(schedule, [ov], now)
    # override 만료 + 피크도 종료(17:00 미포함) → 기본 24.0
    assert state.setpoint == 24.0


def test_B7_setpoint_override_already_expired() -> None:
    """B7: override expires 15:00(이미 지남), now=15:00 → 만료 무시 → 피크 23.0."""
    schedule = _make_schedule()
    ov = _make_setpoint_override(
        22.0,
        effective_until=datetime(2026, 7, 8, 15, 0, tzinfo=KST),
    )
    now = datetime(2026, 7, 8, 15, 0, tzinfo=KST)
    state = resolve_schedule_state(schedule, [ov], now)
    # override 만료 → 피크(14~17) 내 → 23.0
    assert state.setpoint == 23.0


def test_B8_setpoint_override_outside_peak() -> None:
    """B8: now=11:00(피크 밖), override 22.0 expires 14:00 → 22.0."""
    schedule = _make_schedule()
    ov = _make_setpoint_override(
        22.0,
        effective_until=datetime(2026, 7, 8, 14, 0, tzinfo=KST),
    )
    now = datetime(2026, 7, 8, 11, 0, tzinfo=KST)
    state = resolve_schedule_state(schedule, [ov], now)
    assert state.setpoint == 22.0


def test_B9_setpoint_gate_on_occupied_false() -> None:
    """B9 ⭐: occupied=False 시각(일요일)에 유효한 setpoint override → setpoint 무의미(None)."""
    schedule = _make_schedule()
    ov = _make_setpoint_override(
        22.0,
        effective_until=datetime(2026, 7, 5, 18, 0, tzinfo=KST),
    )
    # 일요일(7/5) = 정기 휴무
    now = datetime(2026, 7, 5, 14, 0, tzinfo=KST)
    state = resolve_schedule_state(schedule, [ov], now)
    assert state.occupied is False
    assert state.setpoint is None  # occupied=False → setpoint 무의미


# ---------------------------------------------------------------------------
# §1-C  방어 — 깨진 입력 (C1~C6)
# ---------------------------------------------------------------------------


def test_C1_empty_schedule_no_crash() -> None:
    """C1: schedule = {}(빈 객체 = 모든 필드 기본값) → occupied=False, 크래시 금지."""
    broken = StoreSchedule.model_validate({})  # pydantic default로 빈 객체
    now = datetime(2026, 7, 8, 15, 0, tzinfo=KST)
    state = resolve_schedule_state(broken, [], now)
    assert state.occupied is False  # 안전 강하


def test_C2_none_schedule_safe_fallback(caplog: pytest.LogCaptureFixture) -> None:
    """C2: schedule=None (파싱 실패 시뮬레이션) → 안전 강하 + 에러 로그, 크래시 금지."""
    now = datetime(2026, 7, 8, 15, 0, tzinfo=KST)
    with caplog.at_level(logging.ERROR):
        state = resolve_schedule_state(None, [], now)  # type: ignore[arg-type]
    assert state.occupied is False
    assert state.setpoint is None
    assert caplog.records, "에러 로그가 찍혀야 함"


def test_C3_open_equals_close_raises_validation_error() -> None:
    """C3: open == close → ValidationError (P1-1: 역전·동일 금지).
    깨진 JSONB 데이터는 model_validate 시점에 차단 → 안전 강하는 C2 패턴으로."""
    with pytest.raises(ValidationError):
        OperatingHourGroup(days=[1, 2, 3, 4, 5], open="10:00", close="10:00")


def test_C4_overlapping_peaks_raises_validation_error() -> None:
    """C4: peaks 겹침 → ValidationError (P1-1 validator).
    겹침 데이터는 PUT /schedule 400 반환, 또는 직접 생성 시 ValidationError."""
    with pytest.raises(ValidationError):
        TemperatureSchedule(
            default_c=24.0,
            peaks=[
                PeakPeriod(start="14:00", end="17:00", target_c=23.0),
                PeakPeriod(start="13:00", end="18:00", target_c=21.0),  # 겹침
            ],
        )


def test_C5_setpoint_override_no_effective_until_ignored(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """C5: setpoint override에 effective_until=None → 무시 + 에러 로그 (무기한 취급 금지)."""
    schedule = _make_schedule()
    ov = ControlOverride(
        id="broken-setpoint",
        store_id="test-store",
        kind="setpoint",
        payload={"target_temp_c": 22.0},
        effective_from=datetime(2026, 1, 1, 0, 0, tzinfo=KST),
        effective_until=None,  # broken: setpoint 오버라이드는 반드시 만료 시각 필요
        status="active",
    )
    now = datetime(2026, 7, 8, 15, 0, tzinfo=KST)
    with caplog.at_level(logging.ERROR):
        state = resolve_schedule_state(schedule, [ov], now)
    # override 무시 → 피크 적용
    assert state.setpoint == 23.0
    assert caplog.records, "에러 로그가 찍혀야 함"


def test_C6_out_of_range_days_raises_validation_error() -> None:
    """C6: days에 범위 밖 값(-1, 0, 8) → DTO 검증에서 ValidationError.

    OperatingHourGroup.validate_times 가 1~7 범위 밖을 거부한다.
    resolve_schedule_state에 도달하기 전에 모델 생성 자체가 실패해야 한다.
    """
    with pytest.raises(ValidationError):
        OperatingHourGroup(
            days=[-1, 0, 1, 2, 3, 4, 5, 8],  # -1, 0, 8 범위 위반
            open="10:00",
            close="22:00",
        )


# ---------------------------------------------------------------------------
# §1-D  타임존 (D1~D3)
# ---------------------------------------------------------------------------


def test_D1_utc_now_converted_to_kst() -> None:
    """D1: UTC 2026-07-08T01:00:00Z = KST 수 10:00 → KST 변환 후 occupied=True."""
    schedule = _make_schedule()
    now_utc = datetime(2026, 7, 8, 1, 0, tzinfo=UTC)  # KST 10:00 수요일
    state = resolve_schedule_state(schedule, [], now_utc)
    assert state.occupied is True


def test_D2_utc_day_differs_from_kst_day() -> None:
    """D2: UTC 2026-07-04T16:00Z = KST 일요일 01:00.

    UTC 기준 → 토(isoweekday=6, 16:00 → occupied=True)로 잘못 판정될 수 있음.
    KST 기준 → 일(isoweekday=7, 01:00) = 정기 휴무 → occupied=False.
    """
    schedule = _make_schedule()
    now_utc = datetime(2026, 7, 4, 16, 0, tzinfo=UTC)  # KST 7/5 01:00 (일요일)
    state = resolve_schedule_state(schedule, [], now_utc)
    assert state.occupied is False  # KST 기준 일요일


def test_D3_naive_datetime_raises() -> None:
    """D3: naive datetime(tzinfo 없음) → ValueError (KST 가정 금지 — 규칙 고정)."""
    schedule = _make_schedule()
    naive_now = datetime(2026, 7, 8, 15, 0)  # tzinfo 없음
    with pytest.raises(ValueError):
        resolve_schedule_state(schedule, [], naive_now)


# ---------------------------------------------------------------------------
# §E  on/off override 단위 케이스 (E1~E3)
# ---------------------------------------------------------------------------


def test_E1_off_indefinite_kill_switch() -> None:
    """E1: off 무기한(effective_until=None) → occupied=False (킬스위치).

    평일 영업 중이라도 off 하드 게이트에서 즉시 정지.
    """
    schedule = _make_schedule()
    off_ov = _make_kind_override("off")  # effective_until=None
    now = datetime(2026, 7, 8, 15, 0, tzinfo=KST)  # 평일 15:00 영업 중
    state = resolve_schedule_state(schedule, [off_ov], now)
    assert state.occupied is False
    assert state.setpoint is None


def test_E2_on_override_outside_hours_forces_occupied() -> None:
    """E2: on 오버라이드 활성 — 영업 외(일요일)에도 occupied=True 강제운영."""
    schedule = _make_schedule()
    on_ov = _make_kind_override("on")
    now = datetime(2026, 7, 5, 14, 0, tzinfo=KST)  # 일요일 = 정기 휴무
    state = resolve_schedule_state(schedule, [on_ov], now)
    assert state.occupied is True


def test_E3_off_beats_setpoint_override() -> None:
    """E3: off + setpoint 공존 → off 하드 게이트 → occupied=False, setpoint=None.

    off와 setpoint는 서로 다른 축이라 공존 가능하지만 off가 최상위 게이트.
    """
    schedule = _make_schedule()
    off_ov = _make_kind_override("off")
    sp_ov = _make_setpoint_override(
        22.0,
        effective_until=datetime(2026, 7, 8, 22, 0, tzinfo=KST),
    )
    now = datetime(2026, 7, 8, 15, 0, tzinfo=KST)
    state = resolve_schedule_state(schedule, [off_ov, sp_ov], now)
    assert state.occupied is False
    assert state.setpoint is None


# ---------------------------------------------------------------------------
# §U  compute_setpoint_until (U1~U7)
# ---------------------------------------------------------------------------


def test_U1_setpoint_until_single_period_close() -> None:
    """U1: 단일구간 — now=15:00, close=22:00 → 22:00."""
    schedule = _make_schedule()  # 평일 10~22
    now = datetime(2026, 7, 8, 15, 0, tzinfo=KST)  # 수요일 15:00
    result = compute_setpoint_until(schedule, now)
    assert result == datetime(2026, 7, 8, 22, 0, tzinfo=KST)


def test_U2_setpoint_until_close_24h_midnight() -> None:
    """U2: close='24:00' 24h 영업 → 익일 자정(00:00)."""
    schedule = StoreSchedule(
        operating=OperatingSchedule(
            hours=[
                OperatingHourGroup(
                    days=[3],
                    open="00:00",
                    close="24:00",
                )
            ]
        )
    )
    now = datetime(2026, 7, 8, 15, 0, tzinfo=KST)  # 수요일
    result = compute_setpoint_until(schedule, now)
    assert result == datetime(2026, 7, 9, 0, 0, tzinfo=KST)


def test_U3_setpoint_until_holiday_midnight() -> None:
    """U3: 공휴일(closed_on_holidays=True) → 익일 자정."""
    schedule = _make_schedule()  # closed_on_holidays=True
    now = datetime(2026, 5, 5, 14, 0, tzinfo=KST)  # 어린이날
    result = compute_setpoint_until(schedule, now)
    assert result == datetime(2026, 5, 6, 0, 0, tzinfo=KST)


def test_U4_setpoint_until_special_custom_close() -> None:
    """U4: special_day custom close=18:00, now=13:00 → 18:00."""
    schedule = _make_schedule()  # 7/20 custom 12:00~18:00
    now = datetime(2026, 7, 20, 13, 0, tzinfo=KST)
    result = compute_setpoint_until(schedule, now)
    assert result == datetime(2026, 7, 20, 18, 0, tzinfo=KST)


def test_U5_setpoint_until_multi_period_nearest_close() -> None:
    """U5: 다중구간 P1-2 회귀 — now=12:00(첫 구간 안) → 14:00(가장 가까운 종료).

    브레이크타임 매장: 수 11:00-14:00 + 17:00-22:00.
    첫 구간 close=14:00가 더 가깝다 → 14:00 반환.
    """
    schedule = _make_multi_period_schedule()
    now = datetime(2026, 7, 8, 12, 0, tzinfo=KST)  # 수요일 12:00, 첫 구간 안
    result = compute_setpoint_until(schedule, now)
    assert result == datetime(2026, 7, 8, 14, 0, tzinfo=KST)


def test_U6_setpoint_until_multi_period_second_period() -> None:
    """U6: 다중구간 — now=20:00(두 번째 구간 안) → 22:00."""
    schedule = _make_multi_period_schedule()
    now = datetime(2026, 7, 8, 20, 0, tzinfo=KST)
    result = compute_setpoint_until(schedule, now)
    assert result == datetime(2026, 7, 8, 22, 0, tzinfo=KST)


def test_U7_setpoint_until_after_business_hours_midnight() -> None:
    """U7: 영업 지난 시각 — now=23:00, close=22:00 → 익일 자정."""
    schedule = _make_schedule()
    now = datetime(2026, 7, 8, 23, 0, tzinfo=KST)  # 수요일 23:00 영업 종료 후
    result = compute_setpoint_until(schedule, now)
    assert result == datetime(2026, 7, 9, 0, 0, tzinfo=KST)


# ---------------------------------------------------------------------------
# §F  미래 effective_from / 경계(from==now) (F1~F2)
# ---------------------------------------------------------------------------


def test_F1_future_effective_from_not_yet_applied() -> None:
    """F1: effective_from이 now보다 미래인 override는 아직 미적용 (예약 핵심 개념).

    08 §2: '예약 = effective_from이 미래인 오버라이드'.
    """
    schedule = _make_schedule()
    future_from = datetime(2026, 7, 8, 16, 0, tzinfo=KST)
    ov = _make_setpoint_override(
        22.0,
        effective_from=future_from,  # now보다 1시간 후
        effective_until=datetime(2026, 7, 8, 22, 0, tzinfo=KST),
    )
    now = datetime(2026, 7, 8, 15, 0, tzinfo=KST)
    state = resolve_schedule_state(schedule, [ov], now)
    # override 미적용 → 피크(14~17) 적용
    assert state.setpoint == 23.0


def test_F2_override_effective_from_equals_now_included() -> None:
    """F2: effective_from == now → 반개구간 [from, until) → from 포함, override 적용."""
    schedule = _make_schedule()
    now = datetime(2026, 7, 8, 15, 0, tzinfo=KST)
    ov = _make_setpoint_override(
        22.0,
        effective_from=now,  # 정확히 now
        effective_until=datetime(2026, 7, 8, 22, 0, tzinfo=KST),
    )
    state = resolve_schedule_state(schedule, [ov], now)
    assert state.setpoint == 22.0


# ---------------------------------------------------------------------------
# §P  P2 추가 케이스 (P1~P2)
# ---------------------------------------------------------------------------


def test_P1_special_custom_missing_open_close_raises_validation_error() -> None:
    """P1: special custom인데 open/close 누락 → ValidationError (P1-1 validator).

    깨진 DB 데이터는 model_validate 시점에 차단 → 안전 강하는 C2 경로.
    """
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
        ("12:00", "24:30"),  # 24:00 특례 밖 — 종전엔 통과 후 compute_setpoint_until에서 500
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


def test_P2_24h_close_always_occupied() -> None:
    """P2: close='24:00' 24h 영업 → 자정 직전(23:59)도 occupied=True."""
    schedule = StoreSchedule(
        operating=OperatingSchedule(
            hours=[
                OperatingHourGroup(
                    days=[3],
                    open="00:00",
                    close="24:00",
                )
            ]
        )
    )
    now = datetime(2026, 7, 8, 23, 59, tzinfo=KST)  # 수요일 23:59
    state = resolve_schedule_state(schedule, [], now)
    assert state.occupied is True


# ---------------------------------------------------------------------------
# §S  strip_past_special_days (S1~S4)
# ---------------------------------------------------------------------------


def test_S1_strip_past_special_days_removes_past_only() -> None:
    """S1: 과거 날짜의 special_days만 선택적으로 제거하고, 오늘 및 미래 날짜는 보존."""
    schedule = StoreSchedule(
        operating=OperatingSchedule(
            special_days=[
                SpecialDay(date="2026-07-15", kind="closed", label="어제"),
                SpecialDay(date="2026-07-16", kind="closed", label="오늘"),
                SpecialDay(date="2026-07-17", kind="closed", label="내일"),
            ]
        )
    )
    # now가 2026-07-16 KST 기준일 때
    now_kst = datetime(2026, 7, 16, 12, 0, tzinfo=KST)
    cleaned = strip_past_special_days(schedule, now_kst)

    assert len(cleaned.operating.special_days) == 2
    dates = [sd.date for sd in cleaned.operating.special_days]
    assert "2026-07-16" in dates
    assert "2026-07-17" in dates
    assert "2026-07-15" not in dates


def test_S2_strip_past_special_days_no_change_returns_same_instance() -> None:
    """S2: 과거 날짜가 없는 경우 새로운 인스턴스를 만들지 않고 원본 그대로 반환."""
    schedule = StoreSchedule(
        operating=OperatingSchedule(
            special_days=[
                SpecialDay(date="2026-07-16", kind="closed", label="오늘"),
                SpecialDay(date="2026-07-17", kind="closed", label="내일"),
            ]
        )
    )
    now_kst = datetime(2026, 7, 16, 12, 0, tzinfo=KST)
    cleaned = strip_past_special_days(schedule, now_kst)
    assert cleaned is schedule  # 같은 인스턴스 반환해야 함


def test_S3_strip_past_special_days_timezone_aware_required() -> None:
    """S3: now가 naive datetime인 경우 ValueError를 발생시킴."""
    schedule = StoreSchedule(operating=OperatingSchedule(special_days=[]))
    naive_now = datetime(2026, 7, 16, 12, 0)
    with pytest.raises(ValueError, match="now must be timezone-aware"):
        strip_past_special_days(schedule, naive_now)


def test_S4_strip_past_special_days_cross_timezone_kst_preservation() -> None:
    """S4: 컨테이너 타임존이 UTC인 환경을 시뮬레이션하기 위해 UTC now를 넘겼을 때도 KST 기준 자정으로 정확히 비교하는지 검증."""
    schedule = StoreSchedule(
        operating=OperatingSchedule(
            special_days=[
                SpecialDay(date="2026-07-15", kind="closed", label="어제"),
                SpecialDay(date="2026-07-16", kind="closed", label="오늘"),
            ]
        )
    )
    # KST 2026-07-16 02:00 = UTC 2026-07-15 17:00
    # UTC 기준 date는 15일이지만 KST 기준 date는 16일이므로, KST 오늘 기준 15일은 과거가 되어 제거되어야 함.
    now_utc = datetime(2026, 7, 15, 17, 0, tzinfo=timezone.utc)
    cleaned = strip_past_special_days(schedule, now_utc)

    dates = [sd.date for sd in cleaned.operating.special_days]
    assert "2026-07-16" in dates
    assert "2026-07-15" not in dates
