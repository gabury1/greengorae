"""application · Helper — 매장 스케줄 값객체를 응답 본문 모양으로 옮긴다.

`GetStoreScheduleUsecase`(조회)와 `SaveStoreScheduleUsecase`(저장)가 나눠 쓴다. 둘은 같은
스케줄을 같은 모양으로 내보내므로, 각자 손으로 옮겨 담으면 그 순간 응답 계약이 두 벌이 된다.

- 도메인 값객체 `StoreSchedule` 의 필드를 골라 `StoreScheduleResult` 로 엮는다.
- 판정하는 업무 규칙이 없다. 과거 special_days 를 걷는 판정은 도메인 서비스
  (`strip_past_special_days`)가 지고, 여기 도착할 때는 이미 정리된 값이다.
- 도메인 서비스를 부르지도 않는다. 값을 옮기기만 한다.
- 부작용이 없다. 시계·저장소를 안 만져 포트를 받지 않는다.
- NOTICE 돌려주는 타입은 여기 살지 않는다 — `result/store_schedule_result.py` 다.
  usecase 둘이 그것을 돌려주므로 `Result.md` §자리에 따라 `result/` 로 나갔고, 여기는
  그것을 채우는 손발만 진다.
"""

from app.core.application.store.schedule.result.store_schedule_result import (
    OperatingHourGroupResult,
    OperatingScheduleResult,
    PeakPeriodResult,
    SpecialDayResult,
    StoreScheduleResult,
    TemperatureScheduleResult,
)
from app.core.domain.models.store.values.schedule import StoreSchedule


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
