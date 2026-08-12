"""application · Result — 사장님이 보는 영업시간.

`GetStoreSettingsUsecase`(조회)가 설정 봉투에 품어 내고, `UpdateStoreBusinessHoursUsecase`
(저장)가 저장 결과 봉투에 품어 낸다. 돌려주는 usecase 가 둘이라 `result/` 에 산다.

조회 투영 `BusinessHoursView` 에서 옮겨 담는다 — 투영을 통째로 품지 않는다. 저장 쪽은
자기가 정규화해 만든 dict 에서 담는다(그 경로는 아직 dict 를 거친다 — `stores.business_hours`
가 스키마 없는 JSONB 라, 쓰기 정규화의 정본이 유즈케이스 안에 있다).
"""

from typing import Any, Optional

from pydantic import BaseModel, Field

from app.core.ports.contracts.store import BusinessHoursView

WEEKDAY_KEYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


class BusinessDayHoursResult(BaseModel):
    """`WeeklyBusinessHoursResult` 의 한 칸 — 그 요일의 여닫이."""

    open: Optional[str] = None  # "HH:MM". 저장값이 깨졌으면 없다.
    close: Optional[str] = None  # "HH:MM". 자정 마감은 "24:00" 이다.


class WeeklyBusinessHoursResult(BaseModel):
    """요일별 영업시간. 일곱 키가 **항상** 나간다 — 쉬는 요일은 그 값이 null 이다.

    키를 빼지 않는 것이 계약이다. 소비자가 요일 일곱을 그려 놓고 값만 채우기 때문에,
    키가 빠지면 화면이 요일을 잃는다. 그 보장은 **이 필드 선언 자체**가 진다(전부
    기본값 None) — 조립 코드가 아니다. 저장값에 요일이 하나만 있어도 응답은 일곱이다.
    """

    mon: Optional[BusinessDayHoursResult] = None
    tue: Optional[BusinessDayHoursResult] = None
    wed: Optional[BusinessDayHoursResult] = None
    thu: Optional[BusinessDayHoursResult] = None
    fri: Optional[BusinessDayHoursResult] = None
    sat: Optional[BusinessDayHoursResult] = None
    sun: Optional[BusinessDayHoursResult] = None


class BusinessHoursOverrideResult(BaseModel):
    """`BusinessHoursResult.overrides` 의 한 줄 — 그날만 주간 영업시간을 덮어쓴다."""

    date: str  # "YYYY-MM-DD".
    closed: Optional[bool] = None  # 참이면 그날 휴무 — open/close 는 뜻이 없다.
    reason: Optional[str] = None  # 관리자가 적은 사유. 안 적었으면 없다.
    open: Optional[str] = None  # "HH:MM". `closed` 면 없다.
    close: Optional[str] = None  # "HH:MM". 없는 조건은 open 과 같다.


class BusinessHoursResult(BaseModel):
    """사장님이 보는 영업시간 — 주간 영업시간 + 특정 날짜 예외."""

    weekly: WeeklyBusinessHoursResult = Field(default_factory=WeeklyBusinessHoursResult)
    overrides: list[BusinessHoursOverrideResult] = Field(default_factory=list)

    @classmethod
    def of(cls, view: BusinessHoursView) -> "BusinessHoursResult":
        """조회 투영 → 결과.

        투영은 저장된 옛 값을 그대로 받으려고 느슨하다 — `weekly` 자체가 None 일 수 있다
        (저장값에 `"weekly": null` 이 실재한다). 여기서 하는 일은 **타입 변환**이고,
        요일 일곱이 나가는 보장은 `WeeklyBusinessHoursResult` 의 필드 선언이 진다
        (실측: 이 순회에서 None 인 요일을 빼도 응답은 그대로 일곱이다).
        """
        weekly = view.weekly
        return cls(
            weekly=WeeklyBusinessHoursResult(
                **{day: _day_of(getattr(weekly, day, None)) for day in WEEKDAY_KEYS}
            ),
            overrides=[
                BusinessHoursOverrideResult(
                    date=o.date,
                    closed=o.closed,
                    reason=o.reason,
                    open=o.open,
                    close=o.close,
                )
                for o in view.overrides
            ],
        )

    @classmethod
    def of_stored_dict(cls, stored: dict[str, Any]) -> "BusinessHoursResult":
        """쓰기 경로가 방금 만든 dict → 결과.

        저장 유즈케이스는 자기가 정규화한 dict 를 손에 쥐고 있어 투영을 다시 읽지 않는다.
        그 dict 는 이미 7요일 키를 갖췄지만, 그 보장을 여기서 다시 세우지 않고 투영과 같은
        길로 보낸다 — 두 경로가 다른 모양을 내면 그게 곧 계약이 갈리는 자리다.
        """
        return cls.of(BusinessHoursView.model_validate(stored))


def _day_of(day: object) -> Optional[BusinessDayHoursResult]:
    """요일 한 칸을 옮긴다 — 일곱 번 같은 변환을 하므로 뺐다."""
    if day is None:
        return None
    return BusinessDayHoursResult(open=getattr(day, "open", None), close=getattr(day, "close", None))
