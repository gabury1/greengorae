"""application · Helper — 매장 스케줄 값객체를 응답 본문 모양으로 옮긴다.

`GetStoreScheduleUsecase`(조회)와 `SaveStoreScheduleUsecase`(저장)가 나눠 쓴다. 둘은 같은
스케줄을 같은 모양으로 내보내므로, 각자 손으로 옮겨 담으면 그 순간 응답 계약이 두 벌이 된다.

- 도메인 값객체 `StoreSchedule` 의 필드를 골라 `StoreScheduleResult` 로 엮는다.
- 판정하는 업무 규칙이 없다. 과거 special_days 를 걷는 판정은 도메인 서비스
  (`strip_past_special_days`)가 지고, 여기 도착할 때는 이미 정리된 값이다.
- 도메인 서비스를 부르지도 않는다. 값을 옮기기만 한다.
- 부작용이 없다. 시계·저장소를 안 만져 포트를 받지 않는다.

⚠️ **`Result.md` §자리("전용 파일을 만들지 않는다 — 자기를 반환하는 usecase 파일 안에
둔다")를 여기서 어긴다.** 그 규칙이 막으려는 것은 *짝 없이 떠도는 Result* 인데, 이 Result 를
반환하는 usecase 가 **둘**이라 "그 usecase 파일"이 하나로 정해지지 않는다. 한쪽에 두고
다른 쪽이 가져다 쓰면 usecase 사이에 결합이 생기고, 각자 두면 같은 응답 모양이 두 벌이 된다.
그래서 조립 함수를 짝으로 삼아 여기 함께 둔다 — 이 파일 하나를 읽으면 "무엇이 나가는가"와
"어떻게 채워지는가"가 같이 읽힌다.
"""

from typing import Optional

from pydantic import BaseModel

from app.core.domain.models.store.values.schedule import StoreSchedule


class OperatingHourGroupResult(BaseModel):
    """application · Result — 같은 영업시간을 공유하는 요일 묶음 하나.

    `GetStoreScheduleUsecase`·`SaveStoreScheduleUsecase` 반환의 중첩.
    """

    days: list[int]  # ISO isoweekday — 1=월 … 7=일. 도메인이 그 범위 밖을 거부한다.
    open: str  # "HH:MM".
    close: str  # "HH:MM". 자정 마감은 "24:00" 이다. 도메인이 open >= close 를 거부한다.


class SpecialDayResult(BaseModel):
    """application · Result — 주간 영업시간을 덮어쓰는 특정 날짜 하나.

    `GetStoreScheduleUsecase`·`SaveStoreScheduleUsecase` 반환의 중첩. 지난 날짜는
    도메인 서비스가 걷은 뒤라 여기 오지 않는다.
    """

    date: str  # "YYYY-MM-DD".
    kind: str  # `closed`(휴무) · `custom`(그날만의 영업시간).
    open: Optional[str] = None  # "HH:MM". `closed` 면 없다 — `custom` 이면 도메인이 강제한다.
    close: Optional[str] = None  # "HH:MM". 없는 조건은 open 과 같다.
    label: Optional[str] = None  # 관리자가 붙인 메모. 안 붙였으면 없다.


class PeakPeriodResult(BaseModel):
    """application · Result — 기본 목표온도를 덮어쓰는 시간대 하나.

    `GetStoreScheduleUsecase`·`SaveStoreScheduleUsecase` 반환의 중첩.
    """

    start: str  # "HH:MM".
    end: str  # "HH:MM". 도메인이 start >= end 를 거부한다.
    target_c: float  # 섭씨. 이 구간 동안 `default_c` 대신 쓴다.


class OperatingScheduleResult(BaseModel):
    """application · Result — 영업시간 갈래 전체.

    `GetStoreScheduleUsecase`·`SaveStoreScheduleUsecase` 반환의 중첩.
    """

    hours: list[OperatingHourGroupResult]
    special_days: list[SpecialDayResult]
    closed_on_holidays: bool  # 참이면 공휴일에 쉰다 — `special_days` 에 일일이 안 적어도 된다.


class TemperatureScheduleResult(BaseModel):
    """application · Result — 목표온도 갈래 전체.

    `GetStoreScheduleUsecase`·`SaveStoreScheduleUsecase` 반환의 중첩.
    """

    default_c: float  # 섭씨. peak 구간이 아닌 동안의 목표. 도메인이 10~40℃ 밖을 거부한다.
    peaks: list[PeakPeriodResult]


class StoreScheduleResult(BaseModel):
    """application · Result — 매장 스케줄 화면의 응답 본문.

    `GetStoreScheduleUsecase`(조회)와 `SaveStoreScheduleUsecase`(저장)가 함께 반환하며
    그대로 응답 본문이 된다 — 저장은 "저장된 결과"를 같은 모양으로 되돌려준다.
    도메인 값객체 `StoreSchedule` 에서 옮겨 담는다.
    """

    operating: OperatingScheduleResult
    temperature: TemperatureScheduleResult


def to_schedule_result(schedule: StoreSchedule) -> StoreScheduleResult:
    """도메인 스케줄 값객체를 응답 본문 모양으로 옮긴다."""
    return StoreScheduleResult(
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
