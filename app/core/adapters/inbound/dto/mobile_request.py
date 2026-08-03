"""모바일 앱 → tempio-server 인바운드 HTTP 요청 바디 스키마 모음.

목적: 쾌적도 피드백·온도범위·영업시간(주간/예외일) 설정 등 모바일이 POST/PUT로
보내는 JSON을 pydantic 모델로 검증·파싱해, 유스케이스에 넘길 안전한 입력을 만든다.
핵심책임: wire 형태 정의와 입력 검증만 담당(모든 모델 extra="forbid"로 오탈자 필드 거부).
여기 검증은 "채널이 받아도 되는 모양이냐"까지다 — 업무가 성립하는 값이냐는 안쪽이 본다.

NOTICE **피드백 종류만 도메인 어휘(`FeedbackType`)를 필드 타입으로 든다.** 다른 모델은
원시값만 담는다. 앱 표기(`"hot"`)를 업무 어휘로 세우는 사전이 여기 있고(`WIRE_FEEDBACK_TYPES`),
그래서 **그 어휘 목록이 곧 wire 계약**이 된다 — 유즈케이스에 같은 목록을 두 번 적지 않으려고
일부러 묶은 것이다(2026-08-03, 아래 상수 주석에 근거와 되돌리는 법).
"""

from datetime import date
from typing import Annotated, Optional

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field

from app.core.domain.models.feedback.enums import FeedbackType


# 모바일 앱이 피드백 종류를 적어 보내는 말. **채널 표기이지 업무 어휘가 아니다** — 업무 어휘는
# `FeedbackType` 하나뿐이고, 여기 있는 것은 앱이 그것을 어떻게 줄여 쓰는지의 사전이다.
#
# NOTICE 이 표에 없는 값은 도메인 어휘로 그대로 넘어간다(`.get(v, v)`). 즉 `FeedbackType` 에
# 값을 늘리면 앱이 그 이름을 그대로 보낼 수 있게 된다 — 어휘와 wire 를 일부러 묶은 것이다
# (2026-08-03). 피드백 종류를 늘린다는 것은 앱에 버튼을 늘린다는 뜻이라 둘이 같이 움직이고,
# 갈라 두면 이 표를 어휘와 나란히 손봐야 하는 짝이 하나 더 생긴다.
# 앱이 보내면 안 될 종류가 생기는 날에는 `.get(v, v)` 를 `[v]` 로 좁혀 이 표를 화이트리스트로
# 승격한다 — 그때는 목록이 두 벌이 되는 값을 치른다.
WIRE_FEEDBACK_TYPES = {
    "hot": FeedbackType.TOO_HOT,
    "cold": FeedbackType.TOO_COLD,
    "pause": FeedbackType.PAUSE_AUTOMATION,
}


class FeedbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # 앱 표기(`"hot"`)를 업무 어휘로 세워 받는다. 모르는 값은 `FeedbackType` 이 거부해 422 다.
    type: Annotated[FeedbackType, BeforeValidator(lambda v: WIRE_FEEDBACK_TYPES.get(v, v))]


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
