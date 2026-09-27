"""application · Result — 사장님이 보는 영업시간."""

from typing import Optional

from pydantic import BaseModel, Field

from app.core.domain.models.store.values.business_hours import BusinessHours


class BusinessDayHoursResult(BaseModel):
    """`WeeklyBusinessHoursResult` 의 한 칸 — 그 요일의 여닫이."""

    open: str  # "HH:MM".
    close: str  # "HH:MM". 자정 마감은 "24:00" 이다.


class WeeklyBusinessHoursResult(BaseModel):
    """요일별 영업시간. 일곱 키가 **항상** 나간다 — 쉬는 요일은 그 값이 null 이다.

    키를 빼지 않는 것이 계약이다. 소비자가 요일 일곱을 그려 놓고 값만 채우기 때문에,
    키가 빠지면 화면이 요일을 잃는다. 값객체가 일곱 키를 강제하고, 이 선언이 그대로 받는다.
    """

    mon: Optional[BusinessDayHoursResult]
    tue: Optional[BusinessDayHoursResult]
    wed: Optional[BusinessDayHoursResult]
    thu: Optional[BusinessDayHoursResult]
    fri: Optional[BusinessDayHoursResult]
    sat: Optional[BusinessDayHoursResult]
    sun: Optional[BusinessDayHoursResult]


class BusinessHoursOverrideResult(BaseModel):
    """`BusinessHoursResult.overrides` 의 한 줄 — 그날만 주간 영업시간을 덮어쓴다.

    NOTE 필드 순서가 응답 바이트의 순서다(`date, closed, reason, open, close`). 값객체의 선언
    순서와 다르고, 빈 칸도 null 로 싣는다 — 그래서 값객체를 응답에 그대로 쓰지 않는다.
    """

    date: str  # "YYYY-MM-DD".
    closed: Optional[bool] = None  # 참이면 그날 휴무 — open/close 는 뜻이 없다.
    reason: Optional[str] = None  # 관리자가 적은 사유. 안 적었으면 없다.
    open: Optional[str] = None  # "HH:MM". `closed` 면 없다.
    close: Optional[str] = None  # "HH:MM". 없는 조건은 open 과 같다.


class BusinessHoursResult(BaseModel):
    """사장님이 보는 영업시간 — 주간 영업시간 + 특정 날짜 예외."""

    weekly: WeeklyBusinessHoursResult
    overrides: list[BusinessHoursOverrideResult] = Field(default_factory=list)

    @classmethod
    def of(cls, business_hours: BusinessHours) -> "BusinessHoursResult":
        """값객체 → 결과. 조회와 저장 두 경로가 이 한 길로 응답 모양을 만든다.

        규칙(요일 일곱·시각 형식·날짜순)은 값객체가 이미 세웠다 — 여기서는 옮겨 담기만 한다.
        """
        return cls.model_validate(business_hours.model_dump())
