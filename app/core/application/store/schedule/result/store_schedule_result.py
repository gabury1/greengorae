"""application · Result — 매장 스케줄 화면의 응답 본문.

`GetStoreScheduleUsecase`(조회)와 `SaveStoreScheduleUsecase`(저장)가 함께 돌려준다 —
저장은 "저장된 결과"를 조회와 같은 본문으로 되돌려주기 때문이다. 돌려주는 usecase 가
둘이라 어느 usecase 파일에도 매이지 않고 `result/` 에 산다.

중첩(`OperatingScheduleResult`·`SpecialDayResult` 등)은 이 파일에 함께 둔다 — 저들을
품는 것은 `StoreScheduleResult` 하나뿐이라, `result/` 로 가르는 기준("돌려주는 usecase 가
둘 이상")에 걸리지 않는다.

값은 `of` 가 채운다. 도메인 값객체 `StoreSchedule` 에서 필요한 필드만 골라 옮겨 담는다 —
값객체를 통째로 품지 않는다.
"""

from typing import Optional

from pydantic import BaseModel

from app.core.domain.models.store.values.schedule import StoreSchedule


class OperatingHourGroupResult(BaseModel):
    """같은 영업시간을 공유하는 요일 묶음 하나. `StoreScheduleResult` 의 중첩."""

    days: list[int]  # ISO isoweekday — 1=월 … 7=일. 도메인이 그 범위 밖을 거부한다.
    open: str  # "HH:MM".
    close: str  # "HH:MM". 자정 마감은 "24:00" 이다. 도메인이 open >= close 를 거부한다.


class SpecialDayResult(BaseModel):
    """주간 영업시간을 덮어쓰는 특정 날짜 하나. `StoreScheduleResult` 의 중첩.

    지난 날짜는 도메인 서비스(`strip_past_special_days`)가 걷은 뒤라 여기 오지 않는다.
    """

    date: str  # "YYYY-MM-DD".
    kind: str  # `closed`(휴무) · `custom`(그날만의 영업시간).
    open: Optional[str] = None  # "HH:MM". `closed` 면 없다 — `custom` 이면 도메인이 강제한다.
    close: Optional[str] = None  # "HH:MM". 없는 조건은 open 과 같다.
    label: Optional[str] = None  # 관리자가 붙인 메모. 안 붙였으면 없다.


class PeakPeriodResult(BaseModel):
    """기본 목표온도를 덮어쓰는 시간대 하나. `StoreScheduleResult` 의 중첩."""

    start: str  # "HH:MM".
    end: str  # "HH:MM". 도메인이 start >= end 를 거부한다.
    target_c: float  # 섭씨. 이 구간 동안 `default_c` 대신 쓴다.


class OperatingScheduleResult(BaseModel):
    """영업시간 갈래 전체. `StoreScheduleResult` 의 중첩."""

    hours: list[OperatingHourGroupResult]
    special_days: list[SpecialDayResult]
    closed_on_holidays: bool  # 참이면 공휴일에 쉰다 — `special_days` 에 일일이 안 적어도 된다.


class TemperatureScheduleResult(BaseModel):
    """목표온도 갈래 전체. `StoreScheduleResult` 의 중첩."""

    default_c: float  # 섭씨. peak 구간이 아닌 동안의 목표. 도메인이 10~40℃ 밖을 거부한다.
    peaks: list[PeakPeriodResult]


class StoreScheduleResult(BaseModel):
    """매장 스케줄 화면의 응답 본문 — 조회·저장이 함께 돌려준다."""

    operating: OperatingScheduleResult
    temperature: TemperatureScheduleResult

    @classmethod
    def of(cls, schedule: StoreSchedule) -> "StoreScheduleResult":
        """도메인 값객체 → 결과.

        지난 special_days 를 걷는 판정은 여기 없다 — 도메인 서비스
        (`strip_past_special_days`)가 지고, 도착할 때는 이미 정리된 값이다.
        """
        return cls(
            operating=OperatingScheduleResult(
                hours=[
                    OperatingHourGroupResult(days=g.days, open=g.open, close=g.close)
                    for g in schedule.operating.hours
                ],
                special_days=[
                    SpecialDayResult(
                        date=sd.date,
                        kind=sd.kind,
                        open=sd.open,
                        close=sd.close,
                        label=sd.label,
                    )
                    for sd in schedule.operating.special_days
                ],
                closed_on_holidays=schedule.operating.closed_on_holidays,
            ),
            temperature=TemperatureScheduleResult(
                default_c=schedule.temperature.default_c,
                peaks=[
                    PeakPeriodResult(start=p.start, end=p.end, target_c=p.target_c)
                    for p in schedule.temperature.peaks
                ],
            ),
        )
