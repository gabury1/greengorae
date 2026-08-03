"""application · Helper — 최근 이벤트 원천을 사람이 읽는 문장으로.

`GetMobileRecentEventsUsecase` 가 쓰는 손발이다. 그쪽은 스코프·페이지를 짜고, 여기는
원천 한 행을 화면 문장으로 옮긴다.

세 층으로 갈려 있다:
    read_ir_payload    신뢰 못 할 payload dict 를 읽고 검증한다
    MODE_LABELS·temp_label   값에 이름을 붙인다
    describe_command   경우마다 완성된 문장을 고른다
"""

from dataclasses import dataclass

from app.core.ports.contracts.command import Command
from app.core.ports.contracts.store import RecentEventSourceView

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


@dataclass(frozen=True)
class _CommandPhrase:
    action: str
    body: str
    operation: str


@dataclass(frozen=True)
class _IrPayload:
    """`device_commands.payload` 에서 읽어낸 값. 신뢰 못 할 dict 를 여기서 한 번에 검증한다."""

    mode: int | None
    temp: float | None
    powered_off: bool


def read_ir_payload(payload: dict) -> _IrPayload:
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


def temp_label(temp: float | None) -> str | None:
    """`24.0` → `"24도"`. 불필요한 소수부를 정리한다."""
    if temp is None:
        return None
    digits = str(int(temp)) if temp.is_integer() else str(temp).rstrip("0").rstrip(".")
    return f"{digits}도"


def describe_command(*, mode: str | None, temp: str | None, powered_off: bool) -> _CommandPhrase:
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


def _rows(*pairs: tuple[str, str | None]) -> list[tuple[str, str]]:
    """상세 줄 목록. **값이 없는 줄은 빠진다** — 조건부 append 를 늘어놓지 않기 위해."""
    return [(label, value) for label, value in pairs if value is not None]


@dataclass(frozen=True)
class ProjectedEvent:
    """원천 한 행에서 뽑아낸 화면 조각. **Result 는 아니다** — 조립은 유즈케이스 몫이다.

    그래서 `id`·`created_at` 이 없다. 그 둘은 원천에서 그대로 오는 값이라 조립하는 쪽이
    채운다. 여기 담기는 것은 **문장으로 바뀐 것**뿐이다.
    """

    event_type: str
    action: str
    status: str
    title: str
    body: str
    location: str | None
    details: list[tuple[str, str]]


def project(source: RecentEventSourceView) -> ProjectedEvent:
    if source.source_type == "comfort_feedback":
        return _project_feedback(source)
    if source.source_type == "device_commands":
        return _project_device_command(source)
    raise AssertionError(f"조회 포트가 모르는 원천을 줬다: {source.source_type}")


def _project_feedback(source: RecentEventSourceView) -> ProjectedEvent:
    phrase = FEEDBACK_PROJECTIONS[source.feedback_type or ""]
    return ProjectedEvent(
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


def _project_device_command(source: RecentEventSourceView) -> ProjectedEvent:
    ir = read_ir_payload(source.payload or {})
    mode = MODE_LABELS.get(ir.mode) if ir.mode is not None else None
    temp = temp_label(ir.temp)
    phrase = describe_command(mode=mode, temp=temp, powered_off=ir.powered_off)

    return ProjectedEvent(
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
