"""모바일 앱 '최근 이벤트' 피드 유스케이스."""

from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field

from app.common.error import AppException, MobileErrorCode
from app.common.pagination import CursorCodec
from app.core.domain.models.auth.values.session import MobileSession
from app.core.ports.contracts.command import Command
from app.core.ports.contracts.store import RecentEventSourceView
from app.core.ports.queries.feedback_queries import FeedbackQueries

# fields 순서는 어댑터의 ORDER BY·keyset 튜플과 같아야 한다.
RECENT_EVENTS_CURSOR = CursorCodec(
    fields=("created_at", "source_type", "source_id"),
    invalid=MobileErrorCode.INVALID_MOBILE_RECENT_EVENTS_CURSOR,
)

DISPLAYABLE_COMMAND_STATUSES = ("ACKED",)
DISPLAYABLE_COMMAND_TYPES = ("IR_SEND",)

STATUS_LABELS = {
    "reflected": "요청 반영",
    "applied": "적용 완료",
}

# payload["mode"] 는 펌웨어 uint 다. 정본은 Command._IR_MODE_MAP 이고 여기서는 뒤집어 쓴다.
_MODE_LABELS_BY_CONTRACT = {
    "AUTO": "자동",
    "COOL": "냉방",
    "HEAT": "난방",
    "DRY": "제습",
    "FAN": "송풍",
}
MODE_LABELS = {Command._IR_MODE_MAP[key]: label for key, label in _MODE_LABELS_BY_CONTRACT.items()}


@dataclass(frozen=True)
class _FeedbackPhrase:
    event_type: str
    action: str
    title: str
    body: str


FEEDBACK_PROJECTIONS = {
    "TOO_HOT": _FeedbackPhrase(
        "comfort_feedback_reflected",
        "더워요 요청 반영",
        "더워요 요청이 반영됐습니다",
        "더워요 요청이 시스템에 반영됐습니다.",
    ),
    "TOO_COLD": _FeedbackPhrase(
        "comfort_feedback_reflected",
        "추워요 요청 반영",
        "추워요 요청이 반영됐습니다",
        "추워요 요청이 시스템에 반영됐습니다.",
    ),
    "PAUSE_AUTOMATION": _FeedbackPhrase(
        "automation_pause_reflected",
        "자동제어 중지 요청 반영",
        "자동제어 중지 요청이 반영됐습니다",
        "자동제어 중지 요청이 시스템에 반영됐습니다.",
    ),
}

# 문구 테이블 키가 곧 표시 대상이다 — 목록을 두 벌 적지 않는다.
DISPLAYABLE_FEEDBACK_TYPES = tuple(FEEDBACK_PROJECTIONS)


@dataclass(frozen=True)
class _CommandPhrase:
    action: str
    body: str
    operation: str


def _describe_command(*, mode: str | None, temp: str | None, powered_off: bool) -> _CommandPhrase:
    """명령 하나를 사람이 읽는 문장으로. 경우마다 **완성된 문장**을 고른다.

    조각을 이어 붙이지 않는 이유: 빈 조각이 생기면 이중 공백이 나고, 그걸 뒤에서
    `.replace("  ", " ")` 로 때우게 된다(전 판본이 그랬다).
    """
    if powered_off:
        return _CommandPhrase("자동제어가 전원을 끔", "자동제어가 전원을 껐습니다.", "전원 끄기")
    if mode and temp:
        return _CommandPhrase(
            f"자동제어가 {mode} {temp}로 설정",
            f"자동제어가 {mode} 온도를 {temp}로 설정했습니다.",
            f"{mode} 설정",
        )
    if mode:
        return _CommandPhrase(
            f"자동제어가 {mode} 설정 적용",
            f"자동제어가 {mode} 설정을 적용했습니다.",
            f"{mode} 설정",
        )
    if temp:
        return _CommandPhrase(
            f"자동제어가 {temp}로 설정",
            f"자동제어가 온도를 {temp}로 설정했습니다.",
            "설정",
        )
    return _CommandPhrase("자동제어가 설정 적용", "자동제어가 설정을 적용했습니다.", "설정")


@dataclass(frozen=True)
class _IrPayload:
    """`device_commands.payload` 에서 읽어낸 값. 신뢰 못 할 dict 를 여기서 한 번에 검증한다."""

    mode: int | None
    temp: float | None
    powered_off: bool


def _temp_label(temp: float | None) -> str | None:
    """`24.0` → `"24도"`. 불필요한 소수부를 정리한다."""
    if temp is None:
        return None
    digits = str(int(temp)) if temp.is_integer() else str(temp).rstrip("0").rstrip(".")
    return f"{digits}도"


def _read_ir_payload(payload: dict) -> _IrPayload:
    """외부 dict → 값. 계약 밖 타입은 전부 `None` 으로 접는다.

    `mode` 는 펌웨어 uint 다. `bool` 을 거르는 이유는 파이썬에서 `True` 가 `int` 이기
    때문이다 — 안 거르면 `{"mode": true}` 가 1(냉방)로 읽힌다.
    """
    mode = payload.get("mode")
    temp = payload.get("temp")
    return _IrPayload(
        mode=mode if isinstance(mode, int) and not isinstance(mode, bool) else None,
        temp=float(temp) if isinstance(temp, (int, float)) and not isinstance(temp, bool) else None,
        powered_off=payload.get("power") is False,
    )


def _rows(*pairs: tuple[str, str | None]) -> list[tuple[str, str]]:
    """상세 줄 목록. **값이 없는 줄은 빠진다** — 조건부 append 를 늘어놓지 않기 위해."""
    return [(label, value) for label, value in pairs if value is not None]


def _decode_cursor(cursor: str) -> tuple[datetime, str, str]:
    key = RECENT_EVENTS_CURSOR.decode(cursor)
    try:
        created_at = datetime.fromisoformat(key["created_at"])
    except ValueError:
        raise AppException(MobileErrorCode.INVALID_MOBILE_RECENT_EVENTS_CURSOR)
    return (created_at, key["source_type"], key["source_id"])


def _encode_cursor(source: RecentEventSourceView) -> str:
    return RECENT_EVENTS_CURSOR.encode(
        created_at=source.created_at.isoformat(),
        source_type=source.source_type,
        source_id=source.source_id,
    )


class RecentEventDetailRowResult(BaseModel):
    label: str
    value: str


class RecentEventResult(BaseModel):
    """필드 이름·순서가 곧 wire 계약이다. 앱이 event_type·status 를 enum 으로 파싱한다."""

    id: str
    event_type: str
    created_at: str
    location: Optional[str] = None
    action: str
    status: str
    title: str
    body: str
    detail_rows: list[RecentEventDetailRowResult] = Field(default_factory=list)


class RecentEventsPageResult(BaseModel):
    items: list[RecentEventResult] = Field(default_factory=list)
    next_cursor: Optional[str] = None


class GetMobileRecentEventsUsecase:
    def __init__(self, feedback_repository: FeedbackQueries):
        self.feedback_repository = feedback_repository

    def execute(self, session: MobileSession, limit: int, cursor: str | None) -> RecentEventsPageResult:
        after = _decode_cursor(cursor) if cursor else None
        # limit + 1 — 한 개가 더 오면 다음 페이지가 있다. 그 여분은 응답에서 자른다.
        sources = self.feedback_repository.list_recent_event_sources(
            store_id=session.store_id,
            command_statuses=DISPLAYABLE_COMMAND_STATUSES,
            command_types=DISPLAYABLE_COMMAND_TYPES,
            feedback_types=DISPLAYABLE_FEEDBACK_TYPES,
            limit=limit + 1,
            after=after,
        )
        has_more = len(sources) > limit
        page = sources[:limit]
        return RecentEventsPageResult(
            items=[self._project_source(source) for source in page],
            next_cursor=_encode_cursor(page[-1]) if has_more and page else None,
        )

    def _project_source(self, source: RecentEventSourceView) -> RecentEventResult:
        if source.source_type == "comfort_feedback":
            return self._project_feedback(source)
        if source.source_type == "device_commands":
            return self._project_device_command(source)
        raise AssertionError(f"조회 포트가 모르는 원천을 줬다: {source.source_type}")

    def _project_feedback(self, source: RecentEventSourceView) -> RecentEventResult:
        phrase = FEEDBACK_PROJECTIONS[source.feedback_type or ""]
        return self._event(
            source=source,
            event_type=phrase.event_type,
            action=phrase.action,
            status="reflected",
            title=phrase.title,
            body=phrase.body,
            location=None,
            details=_rows(
                ("동작", phrase.action),
                ("상태", STATUS_LABELS["reflected"]),
            ),
        )

    def _project_device_command(self, source: RecentEventSourceView) -> RecentEventResult:
        ir = _read_ir_payload(source.payload or {})
        mode = MODE_LABELS.get(ir.mode) if ir.mode is not None else None
        temp = _temp_label(ir.temp)
        phrase = _describe_command(mode=mode, temp=temp, powered_off=ir.powered_off)

        return self._event(
            source=source,
            event_type="automation_applied",
            action=phrase.action,
            status="applied",
            title="자동제어 설정이 적용됐습니다",
            body=phrase.body,
            location=source.location,
            details=_rows(
                ("대상", source.location),
                ("동작", phrase.operation),
                ("설정 온도", None if ir.powered_off else temp),
                ("상태", STATUS_LABELS["applied"]),
            ),
        )

    def _event(
        self,
        *,
        source: RecentEventSourceView,
        event_type: str,
        action: str,
        status: str,
        title: str,
        body: str,
        location: str | None,
        details: list[tuple[str, str]],
    ) -> RecentEventResult:
        created_at = source.created_at.isoformat()
        return RecentEventResult(
            id=f"{source.source_type}:{source.source_id}",
            event_type=event_type,
            created_at=created_at,
            location=location,
            action=action,
            status=status,
            title=title,
            body=body,
            detail_rows=[
                RecentEventDetailRowResult(label="발생 시각", value=created_at),
                *[RecentEventDetailRowResult(label=label, value=value) for label, value in details],
            ],
        )
