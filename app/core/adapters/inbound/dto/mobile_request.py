"""모바일 앱 → tempio-server 인바운드 HTTP 요청 바디 스키마 모음.

목적: 쾌적도 피드백·온도범위·영업시간(주간/예외일) 설정 등 모바일이 POST/PUT로
보내는 JSON을 pydantic 모델로 검증·파싱해, 유스케이스에 넘길 안전한 입력을 만든다.
핵심책임: wire 형태 정의와 입력 검증만 담당(모든 모델 extra="forbid"로 오탈자 필드 거부).
주요 협력자: 이 DTO를 받는 것은 inbound 라우터/컨트롤러이며, 여기서 도메인·포트를
직접 부르지 않는다. 도메인 값객체로의 변환은 상위(어댑터/유스케이스 경계)에서 이뤄진다.
"""

from datetime import date
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


# 손님 쾌적도 피드백의 허용 값 3종으로 고정 — 임의 문자열 유입 차단(스키마 레벨 화이트리스트).
FeedbackType = Literal["hot", "cold", "pause"]


class FeedbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: FeedbackType


class TemperatureRangeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    min_c: float
    max_c: float


class BusinessDayHoursRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # open/close 둘 다 Optional — 해당 요일 미영업(휴무)을 null로 표현하기 위함.
    open: Optional[str] = None
    close: Optional[str] = None


class WeeklyBusinessHoursRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # 7요일 전부 명시 필수(기본값 없음) — 요일 하나라도 빠지면 검증 실패시켜
    # 부분 갱신으로 인한 영업시간 누락을 막는다. 값 자체는 휴무(None) 허용.
    mon: Optional[BusinessDayHoursRequest]
    tue: Optional[BusinessDayHoursRequest]
    wed: Optional[BusinessDayHoursRequest]
    thu: Optional[BusinessDayHoursRequest]
    fri: Optional[BusinessDayHoursRequest]
    sat: Optional[BusinessDayHoursRequest]
    sun: Optional[BusinessDayHoursRequest]


class BusinessHoursOverrideRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # 특정 날짜의 예외 영업(공휴일 휴무·단축 등). date만 필수고 나머지는 선택 —
    # closed=True면 open/close 무의미, 단축영업이면 open/close로 덮어쓰는 식.
    date: date
    closed: Optional[bool] = None
    reason: Optional[str] = None
    open: Optional[str] = None
    close: Optional[str] = None


class BusinessHoursRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    weekly: WeeklyBusinessHoursRequest
    # overrides 없으면 예외일 0건으로 취급 — 클라이언트가 필드를 생략해도 안전.
    overrides: list[BusinessHoursOverrideRequest] = Field(default_factory=list)
