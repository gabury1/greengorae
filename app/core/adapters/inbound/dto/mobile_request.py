"""모바일 앱 → tempio-server 인바운드 HTTP 요청 바디 스키마 모음.

목적: 쾌적도 피드백·온도범위·영업시간(주간/예외일) 설정 등 모바일이 POST/PUT로
보내는 JSON을 pydantic 모델로 검증·파싱해, 유스케이스에 넘길 안전한 입력을 만든다.
핵심책임: wire 형태 정의와 입력 검증만 담당(모든 모델 extra="forbid"로 오탈자 필드 거부).
여기 검증은 "채널이 받아도 되는 모양이냐"까지다 — 업무가 성립하는 값이냐는 안쪽이 본다.

NOTE **어휘를 고르는 필드 둘만 도메인 enum 을 필드 타입으로 든다**(`FeedbackType` ·
`OperationMode`). 나머지 모델은 원시값만 담는다. 앱 표기(`"hot"`)를 그 어휘로 세우는 일은
어휘 자신이 하므로(멤버가 표기를 인자로 든다) 여기에는 변환기도 사전도 없다. 대신 **그 어휘
목록이 곧 wire 계약**이 된다 — 일부러 묶은 것이고, 근거와 되돌리는 법은 `FeedbackType` 쪽에
적었다(2026-08-03).
"""

from datetime import date
from typing import Optional
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from app.core.domain.models.feedback.enums import FeedbackType
from app.core.domain.models.zone.enums.operation_mode import OperationMode


class FeedbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # 앱 표기(`"hot"`)가 업무 어휘로 세워져 들어온다 — 그 표기는 `FeedbackType` 멤버가 인자로
    # 들고 있다. 모르는 값은 어휘가 거부해 422 다.
    type: FeedbackType
    # 손님이 저장된 공간. **선택이다 — 앱과 lockstep 이 아니다.** 앱이 자기 존을 고르는
    # 화면은 아직 없고(미결 Q3), 그동안에도 피드백은 받아야 하므로 안 보내면 존 없이
    # 접수된다. 필수로 바꾸면 그날 이후 구버전 앱의 피드백이 전부 422 가 된다.
    # 매장 경계 판정(남의 매장 존이면 거절)은 여기가 아니라 유즈케이스가 진다 —
    # 그 판정에 세션이 필요한데 DTO 는 세션을 모른다.
    zone_id: Optional[UUID] = None


class SetOperationModeRequest(BaseModel):
    """존 하나를 자동/수동으로 돌리는 요청 — 복귀 예약은 **절대 시각**으로 온다.

    프리셋(*"오늘 영업 끝까지"* · *"2·4·8시간"* · *"직접 고르기"*)이 시각을 계산해 채우는
    것은 화면 몫이라 여기 오는 것은 이미 하나의 시각이다. 기간(*"8시간"*)을 그대로 받으면
    그 해석 시점이 서버로 넘어와, 사장님이 화면에서 본 복귀 시각과 실제로 저장되는 시각이
    네트워크 지연만큼 갈린다.

    좌표의 존 축이 없다 — 경로(`/zones/{zone_id}/operation-mode`)가 정하고 본문이 그것을
    말할 자리가 없다(`SaveZoneScheduleRequest` 와 같은 자리).
    """

    model_config = ConfigDict(extra="forbid")

    # 업무 어휘를 필드 타입으로 든다 — `FeedbackRequest.type` 과 같은 자리다. 그래서 그
    # **어휘 목록이 곧 wire 계약**이 되고(`"AUTO"`·`"MANUAL"`), 모르는 값은 어휘가 거부해
    # 422 다. 문자열로 받아 안쪽에서 세우면 그 거절이 500 으로 나간다.
    mode: OperationMode
    # 자동으로 돌아올 시각. **`None` 이 기본이고 그 뜻은 "해제할 때까지"** 다 — 난방철처럼
    # 이 시스템이 할 일이 없는 계절 정지가 정상 운영의 일부라 무기한이 예외가 아니다.
    #
    # `AwareDatetime` 이라 오프셋 없는 시각은 422 다. 여기서 막는 이유는 그것이 **모양**이기
    # 때문이다 — 오프셋이 없으면 어느 순간인지가 정해지지 않아 "지났나" 를 물을 수조차 없다.
    # 그 시각이 과거냐(400)는 값 규칙이라 안쪽이 본다.
    until: Optional[AwareDatetime] = None


class ExpandFeedbackRequest(BaseModel):
    """*"같은 온도인 다른 시간대도 같이 바꿀까요?"* 에 예 를 누른 요청 — **명시 승인**이다.

    이 본문이 오는 것 자체가 승인이고, 그래서 확장이 자동으로 안 번진다. 무엇으로 번질지는
    서버가 정한다 — 좌표 목록을 본문에 담지 않는 것은 그것을 화면이 지어 보내는 순간
    *"사장님이 보고 고른 것"* 과 *"서버가 같은 값이라 판정한 것"* 이 갈릴 수 있기 때문이다.

    승인의 주어인 피드백은 경로(`/feedback/{feedback_id}/expand`)가 정하고 본문이 그것을
    말할 자리가 없다(`SetOperationModeRequest` 와 같은 자리).
    """

    model_config = ConfigDict(extra="forbid")

    # 그 피드백이 남긴 이력 묶음. 접수증(`schedule.group_id`)이 실어 준 값 그대로다.
    # *"그 존의 마지막 묶음"* 으로 서버가 찾지 않고 받는 이유는, 물어보는 사이에 다른
    # 변경이 저장되면 사장님이 승인한 적 없는 변경이 번지기 때문이다.
    group_id: UUID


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
