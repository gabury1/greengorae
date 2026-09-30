"""모바일 앱 → tempio-server 인바운드 HTTP 요청 바디 스키마 모음."""

from datetime import date, time
from typing import Literal, Optional
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from app.core.domain.models.feedback.enums import FeedbackType
from app.core.domain.models.zone.enums.operation_mode import OperationMode
from app.core.domain.models.zone.enums.schedule_kind import ScheduleKind
from app.core.domain.services.zone.zone_schedule_feedback_service import (
    FEEDBACK_HOLD_STEP_MINUTES,
    MAX_FEEDBACK_HOLD_MINUTES,
    MIN_FEEDBACK_HOLD_MINUTES,
)


class FeedbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # 앱 표기(`"down"`)가 업무 어휘로 세워져 들어온다 — 그 표기는 `FeedbackType` 멤버가 인자로
    # 들고 있다. 모르는 값은 어휘가 거부해 422 다.
    type: FeedbackType
    # 손님이 저장된 공간. **선택이다 — 앱과 lockstep 이 아니다.** 앱이 자기 존을 고르는
    # 화면은 아직 없고(미결 Q3), 그동안에도 피드백은 받아야 하므로 안 보내면 존 없이
    # 접수된다. 필수로 바꾸면 그날 이후 구버전 앱의 피드백이 전부 422 가 된다.
    # 매장 경계 판정(남의 매장 존이면 거절)은 여기가 아니라 유즈케이스가 진다 —
    # 그 판정에 세션이 필요한데 DTO 는 세션을 모른다.
    zone_id: Optional[UUID] = None
    # 조정을 누른 시각부터 몇 분만 둘지. 안 보내면 그 요일 끝까지 조정한다 — 이 칸을 모르는
    # 구버전 앱이 `extra="forbid"` 에 안 걸리게 선택으로 둔다. 한도는 도메인 상수 그대로다.
    hold_minutes: Optional[int] = Field(
        default=None,
        ge=MIN_FEEDBACK_HOLD_MINUTES,
        le=MAX_FEEDBACK_HOLD_MINUTES,
        multiple_of=FEEDBACK_HOLD_STEP_MINUTES,
    )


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


# --- 존 시간표 편집 ---
#
# 모양은 대시보드 창구와 같고 타입은 따로다 — 채널 DTO 끼리 import 하면 한 채널의 계약을
# 고치는 날 다른 채널의 wire 가 함께 움직인다. 이름도 대시보드 쪽(`SaveZoneScheduleRequest`)과
# 겹치지 않게 둔다. 같은 이름에 설명 한 줄이라도 갈리면 OpenAPI 스키마 이름이 모듈 경로로
# 바뀌어 대시보드 명세까지 흔든다.
#
# **모양만 본다.** 요일 1~7 · 설정 온도 안전 범위는 `ZoneSchedule` 엔티티가 지고, 편집 종류와
# 칸이 맞는지는 라우터가 유즈케이스 입력으로 세울 때 본다(`build_zone_schedule_ops`).

# 한 번에 받을 편집 수의 상한 — 무제한 배열로 인한 페이로드 폭주만 막는 값이다(업무 규칙이
# 아니다). 요일 7 × 하루 144(시각 스텝 10분)가 이론상 최대다.
_ZONE_SCHEDULE_MAX_OPS = 1008


class MobileZoneScheduleOpRequest(BaseModel):
    """편집 하나 — *"이 좌표를 세워라 · 고쳐라 · 지워라"*.

    `setpoint_c`·`rule` 이 **둘 다 없으면 끄기**다(S3 — 둘 다 `null` 도 같다). 그래서
    `UPDATE` 는 *"안 바꿈"* 을 표현하지 못하고, 바꾼 뒤의 상태를 통째로 싣는다 — `memo` 도
    같은 자리라, 메모만 고치는 편집도 그 행의 설정 온도(또는 규칙)를 함께 실어야 한다.

    `kind` 로 종류를 직접 말할 수 있다. 안 실으면 `setpoint_c`·`rule` 의 모양에서 서버가
    정한다 — `kind` 를 모르는 앱 빌드가 보내는 편집이 그 모양이라 그 길을 닫지 않는다. 모르는
    종류는 어휘가 거부해 422 이고, 값과 어긋난 종류는 모양 규칙이 400 으로 막는다.

    자동제어 중지(`MANUAL`)는 끄기와 값 모양이 같아 `kind` 를 실어야만 세워진다. 이미
    `MANUAL` 인 전환점을 `kind` 없이 고치려는 `UPDATE` 는 409 다 — 받으면 끄기로 바뀐다.
    """

    model_config = ConfigDict(extra="forbid")

    op: Literal["CREATE", "UPDATE", "DELETE"] = Field(
        description="편집 종류. 시각을 옮기는 편집도 UPDATE 다(지우고 다시 세우지 않는다)."
    )
    iso_weekday: int = Field(description="1=월 … 7=일. 편집이 가리키는 지금 좌표의 요일.")
    at: time = Field(description="편집이 가리키는 지금 좌표의 시각(HH:MM 또는 HH:MM:SS).")
    to_iso_weekday: Optional[int] = Field(default=None, description="UPDATE 가 옮길 요일. 생략하면 제자리.")
    to_at: Optional[time] = Field(default=None, description="UPDATE 가 옮길 시각. 생략하면 제자리.")
    kind: Optional[ScheduleKind] = Field(
        default=None,
        description=(
            "CREATE·UPDATE 가 저장할 전환점의 종류. `setpoint_c`·`rule` 과 맞아야 한다 — "
            "SETPOINT 는 `setpoint_c` 만, RULE 은 `rule` 만, OFF·MANUAL 은 둘 다 없이 싣는다. "
            "생략하거나 null 이면 그 둘의 모양에서 정한다(SETPOINT·RULE·OFF 중 하나이고 "
            "MANUAL 은 나오지 않는다). 저장된 종류가 MANUAL 인 전환점을 고치는 UPDATE 는 "
            "이 칸을 실어야 한다 — 안 실으면 409 ZONE_SCHEDULE_KIND_REQUIRED."
        ),
    )
    setpoint_c: Optional[int] = Field(
        default=None,
        description=(
            "CREATE·UPDATE 가 저장할 설정 온도(℃). `rule` 과 함께 실을 수 없다. 둘 다 "
            "생략하거나 null 이면 그 시각부터 끈다."
        ),
    )
    # 모양만 본다 — 조건 개수·비교·범위 같은 값 규칙은 여기서 안 잰다. 그 규칙의 주인은
    # 도메인 `ZoneScheduleRule` 하나이고, 여기서 재면 두 벌이 된다(모듈 docstring).
    rule: Optional[dict] = Field(
        default=None,
        description=(
            'CREATE·UPDATE 가 저장할 규칙(S3) — `{"rules": [...]}` 모양. `setpoint_c` 와 '
            "함께 실을 수 없다. 조건은 1~2개이고 AT_LEAST·AT_MOST 각 최대 1개다."
        ),
    )
    # 길이 상한을 여기서 안 건다 — 그 규칙의 주인은 `ZoneSchedule` 하나이고, 상한을 넘기면
    # 유즈케이스가 그 거절을 400 으로 옮긴다. 여기 베끼면 규칙이 채널 수만큼 갈린다.
    memo: Optional[str] = Field(
        default=None,
        description=(
            "CREATE·UPDATE 가 저장할 메모 — 그 전환점에 이 값을 고른 까닭. "
            "생략하거나 null 이면 안 적은 것이고, UPDATE 에서는 적혀 있던 메모를 지운다."
        ),
    )


class SaveMobileZoneScheduleRequest(BaseModel):
    """점주가 앱에서 존 시간표를 고치는 요청 — **편집 목록**이다.

    보낸 편집만 적용되고 안 보낸 좌표는 그대로 남는다. **순서가 뜻을 가진다** — 좌표를 서로
    넘겨주는 편집은 보낸 차례대로 적용돼야 성립하고, 서버는 재배열하지 않는다.

    좌표의 존 축이 없다 — 경로(`/zones/{zone_id}/schedule`)가 정하고 본문이 그것을 말할
    자리가 없다(`SetOperationModeRequest` 와 같은 자리).
    """

    model_config = ConfigDict(extra="forbid")

    ops: list[MobileZoneScheduleOpRequest] = Field(
        default_factory=list,
        max_length=_ZONE_SCHEDULE_MAX_OPS,
        description=(
            f"적용할 편집들, 보낸 순서대로. 최대 {_ZONE_SCHEDULE_MAX_OPS}개다. "
            "생략하거나 빈 목록이면 아무것도 하지 않는다."
        ),
    )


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
