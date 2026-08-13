"""모바일 앱 → tempio-server 인바운드 HTTP 요청 바디 스키마 모음.

목적: 쾌적도 피드백·온도범위·영업시간(주간/예외일) 설정 등 모바일이 POST/PUT로
보내는 JSON을 pydantic 모델로 검증·파싱해, 유스케이스에 넘길 안전한 입력을 만든다.
핵심책임: wire 형태 정의와 입력 검증만 담당(모든 모델 extra="forbid"로 오탈자 필드 거부).
여기 검증은 "채널이 받아도 되는 모양이냐"까지다 — 업무가 성립하는 값이냐는 안쪽이 본다.

NOTE **피드백 종류만 도메인 어휘(`FeedbackType`)를 필드 타입으로 든다.** 다른 모델은
원시값만 담는다. 앱 표기(`"hot"`)를 그 어휘로 세우는 일은 어휘 자신이 하므로(멤버가 표기를
인자로 든다) 여기에는 변환기도 사전도 없다. 대신 **그 어휘 목록이 곧 wire 계약**이 된다 —
일부러 묶은 것이고, 근거와 되돌리는 법은 `FeedbackType` 쪽에 적었다(2026-08-03).
"""

from datetime import date
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.core.domain.models.feedback.enums import FeedbackType


class FeedbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # 앱 표기(`"hot"`)가 업무 어휘로 세워져 들어온다 — 그 표기는 `FeedbackType` 멤버가 인자로
    # 들고 있다. 모르는 값은 어휘가 거부해 422 다.
    type: FeedbackType
    # 손님이 앉은 공간. **선택이다 — 앱과 lockstep 이 아니다.** 앱이 자기 존을 고르는
    # 화면은 아직 없고(미결 Q3), 그동안에도 피드백은 받아야 하므로 안 보내면 존 없이
    # 접수된다. 필수로 바꾸면 그날 이후 구버전 앱의 피드백이 전부 422 가 된다.
    # 매장 경계 판정(남의 매장 존이면 거절)은 여기가 아니라 유즈케이스가 진다 —
    # 그 판정에 세션이 필요한데 DTO 는 세션을 모른다.
    zone_id: Optional[UUID] = None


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
