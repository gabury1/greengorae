"""application · Helper — 최근 이벤트 원천 한 행을 사람이 읽는 문장으로.

`GetMobileRecentEventsUsecase` 가 쓰는 손발이다. 그쪽이 무엇을 어디부터 보여줄지를 짜고,
여기는 원천 한 행을 받아 제목·본문·상세 줄로 옮긴다. 옮기는 일만 지고, 어느 행을 고를지도
어떻게 페이지로 묶을지도 지지 않는다.

- 값에 이름을 붙이고(`MODE_LABELS`·`temp_label`) 경우마다 완성된 문장을 골라(`describe_command`)
  화면 조각 하나로 엮는다.
- 판정하는 업무 규칙이 없다. 여기 있는 갈래는 전부 "이 값이면 이렇게 쓴다"는 **표현 선택**이지
  업무가 무엇을 옳다고 보는지가 아니다.
- 도메인 서비스를 부르지도 않는다. `Command._IR_MODE_MAP` 을 읽지만 그건 규칙 호출이 아니라
  펌웨어 코드값의 정본을 참조하는 것이다.
- 부작용이 없다. 시계·저장소·발행을 안 만져 포트를 받지 않는다.
- NOTICE **`payload` 는 기기가 올린 값이라 계약 밖 모양이 온다.** 신뢰 검사는 `read_ir_payload`
  한 곳에 모여 있다 — 다른 데서 `payload` 를 직접 파면 그 검사를 우회한다.
- NOTICE `FEEDBACK_PROJECTIONS` 의 키가 곧 피드에 뜨는 피드백 종류다. 유즈케이스가 조회 필터를
  이 키에서 파생하므로, 여기서 한 줄을 빼면 그 종류는 조회 자체에서 빠진다.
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
    """쾌적도 피드백 한 종류에 붙는 고정 문구 묶음."""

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
    """자동제어 명령 한 건을 어떻게 쓸지 — `describe_command` 가 고른 결과."""

    action: str
    body: str
    # 상세 줄의 "동작" 칸에 들어간다. action 보다 짧다.
    operation: str


@dataclass(frozen=True)
class _IrPayload:
    """`device_commands.payload` 에서 읽어낸 값 — `read_ir_payload` 를 거친 뒤의 모양."""

    # 펌웨어 uint. 계약 밖 타입이면 None 으로 접혀 있다.
    mode: int | None
    temp: float | None
    powered_off: bool


def read_ir_payload(payload: dict) -> _IrPayload:
    """기기가 올린 dict 를 읽고 검증한다. 계약 밖 타입은 전부 `None` 으로 접는다.

    검사가 이 한 곳에 모여 있는 이유는 흩어지면 한 곳만 느슨해지는 날이 오기 때문이다 —
    실제로 `temp` 검사가 없어 `{"temp": "abc"}` 가 500 이었다.

    Args:
        payload: `device_commands.payload`. 기기가 올린 값이라 어떤 모양이든 올 수 있다.
    Returns:
        읽어낸 값. 못 읽은 필드는 `None` 이고, `power` 가 명시적으로 `False` 일 때만
        `powered_off` 가 참이다(키가 없으면 전원을 건드리지 않은 명령이다).
    """
    mode = payload.get("mode")
    temp = payload.get("temp")
    return _IrPayload(
        # bool 을 거른다 — 파이썬에서 True 는 int 라 안 거르면 {"mode": true} 가 1(냉방)이 된다.
        mode=mode if isinstance(mode, int) and not isinstance(mode, bool) else None,
        temp=float(temp) if isinstance(temp, (int, float)) and not isinstance(temp, bool) else None,
        powered_off=payload.get("power") is False,
    )


def temp_label(temp: float | None) -> str | None:
    """온도 값에 사람이 읽는 이름을 붙인다.

    Args:
        temp: 섭씨 온도. 못 읽은 값이면 `None`.
    Returns:
        `24.0` → `"24도"`, `24.5` → `"24.5도"`. `temp` 가 `None` 이면 `None` —
        부르는 쪽이 "온도를 말하지 않는 문장"을 고르는 신호로 쓴다.
    """
    if temp is None:
        return None
    digits = str(int(temp)) if temp.is_integer() else str(temp).rstrip("0").rstrip(".")
    return f"{digits}도"


def describe_command(*, mode: str | None, temp: str | None, powered_off: bool) -> _CommandPhrase:
    """명령 하나를 사람이 읽는 문장으로 옮긴다. 경우마다 **완성된 문장**을 고른다.

    조각을 이어 붙이지 않는 이유는 빈 조각이 생기면 이중 공백이 나고, 그걸 뒤에서
    `.replace("  ", " ")` 로 때우게 되기 때문이다(전 판본이 그랬다).

    Args:
        mode: 운전 모드 이름(`"냉방"`). 못 읽었으면 `None`.
        temp: 설정 온도 이름(`"24도"`). 못 읽었으면 `None`.
        powered_off: 전원을 끄는 명령인가. 참이면 나머지 둘은 안 본다 —
            끄는 명령에도 모드·온도가 실려 오지만 화면에서는 뜻이 없다.
    Returns:
        다섯 갈래 중 하나. 어느 갈래든 문장이 완성돼 있어 뒤에서 다듬을 것이 없다.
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
    """상세 줄 목록을 만든다.

    Args:
        *pairs: `(라벨, 값)` 쌍. 값이 `None` 인 쌍은 그 줄이 없다는 뜻이다.
    Returns:
        값이 있는 줄만 순서대로. **값이 없는 줄은 빠진다** — 부르는 쪽이 조건부 append 를
        늘어놓지 않게 하려는 것이다.
    """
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
    """원천 종류를 갈라 그에 맞는 문장으로 옮긴다.

    Args:
        source: 조회 포트가 준 원천 한 행.
    Returns:
        화면에 그릴 조각. `id`·발생 시각은 담기지 않는다.
    Raises:
        AssertionError: 모르는 `source_type` 일 때. 포트와 여기가 함께 늘어야 한다는 신호라
            도메인 예외로 감싸지 않는다 — 클라이언트 입력이 아니라 우리 코드가 갈린 것이다.
    """
    if source.source_type == "comfort_feedback":
        return _project_feedback(source)
    if source.source_type == "device_commands":
        return _project_device_command(source)
    raise AssertionError(f"조회 포트가 모르는 원천을 줬다: {source.source_type}")


def _project_feedback(source: RecentEventSourceView) -> ProjectedEvent:
    """쾌적도 피드백 한 건을 문장으로. 문구가 종류마다 고정이라 고를 것이 없다.

    Args:
        source: `source_type` 이 `comfort_feedback` 인 행.
    Returns:
        `location` 이 없다 — 피드백은 매장 단위라 자리를 가리키지 않는다.
    Raises:
        KeyError: `feedback_type` 이 `FEEDBACK_PROJECTIONS` 에 없을 때. 조회 필터를 그 키에서
            파생하므로 정상 흐름에서는 오지 않는다 — 오면 필터와 표가 갈린 것이다.
    """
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
    """자동제어 명령 한 건을 문장으로. 읽기 → 이름 붙이기 → 문장 고르기 순으로 간다.

    Args:
        source: `source_type` 이 `device_commands` 인 행.
    Returns:
        전원을 끄는 명령이면 설정 온도 줄이 빠진다 — 끌 때 실려 온 온도는 뜻이 없다.
    """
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
