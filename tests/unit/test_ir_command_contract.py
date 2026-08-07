"""`Command.build_ir_command` — 무엇이 유효한 IR 명령인가.

이 계약이 지는 것 둘: 펌웨어가 읽는 **모양**(bool/uint)과 **무엇을 받아들이나**(어휘·범위).

NOTE 어휘 목록은 2026-08-04 이전에 두 벌이었다 — 수동 제어 usecase 가 같은 허용 집합을 손으로
들고 있었고, 그 주석이 스스로 *"한쪽만 늘리면 여기서 통과한 값이 거기서 KeyError 로 500 이
된다"* 고 적어 뒀다. 정본이 이쪽 매핑이므로 검증도 여기로 모았다.
"""

import pytest

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.control import MAX_SAFE_TARGET_TEMP_C, MIN_SAFE_TARGET_TEMP_C
from app.core.ports.contracts.command import Command

MAC = "AA:BB:CC:DD:EE:01"


def build(**overrides) -> Command:
    return Command.build_ir_command(MAC, **{"power": "ON", **overrides})


def test_payload_speaks_the_firmware_types():
    """문자열이 아니라 bool·uint 로 나간다.

    TG-140 의 핵 — 문자열 `"ON"` 을 그대로 실으면 펌웨어가 `doc["power"]|false` 로 읽어
    falsy(=끄기)로 취급했다. 모든 명령이 통째로 씹혔다.
    """
    command = build(power="ON", mode="COOL", fan="MEDIUM", swing="OFF", temp=24)

    assert command.payload == {"power": True, "mode": 1, "fan": 2, "swing": False, "temp": 24}


def test_absent_fields_are_omitted_not_defaulted():
    """안 준 필드는 payload 에서 빠진다 — 펌웨어가 자기 기본값을 쓴다.

    여기서 기본값을 지어 넣으면 "온도는 그대로 두고 모드만 바꾸기" 가 불가능해진다.
    """
    assert build(power="OFF").payload == {"power": False}


@pytest.mark.parametrize(
    ("field", "value", "왜"),
    [
        ("mode", "TURBO", "_IR_MODE_MAP 에 없는 모드"),
        ("mode", "cool", "대소문자가 다르면 매핑이 안 된다"),
        ("fan", "TURBO", "_IR_FAN_MAP 에 없는 풍량"),
        ("power", "LOUD", "켬/끔이 아닌 말 — 안 막으면 조용히 '끄기'가 된다"),
        ("swing", "DIAGONAL", "켬/끔이 아닌 말"),
    ],
)
def test_words_outside_the_contract_are_refused(field, value, 왜):
    """어휘 밖은 거절한다. {왜}

    NOTE `power` 를 특히 재는 이유 — `_coerce_bool` 이 `"ON"` 아닌 것을 **전부 거짓**으로
    접는다. 검증이 없으면 오타 하나가 전원 끄기 명령이 되어 나간다.
    """
    with pytest.raises(AppException) as exc_info:
        build(**{field: value})

    assert exc_info.value.error_code == DeviceErrorCode.DASHBOARD_INVALID_CONTROL_PAYLOAD


@pytest.mark.parametrize(
    ("temp", "왜"),
    [
        (MIN_SAFE_TARGET_TEMP_C - 0.1, "물리 안전 하한 아래"),
        (MAX_SAFE_TARGET_TEMP_C + 0.1, "물리 안전 상한 위"),
        (35, "전에는 통과한 뒤 30 으로 조용히 바뀌던 값"),
        (0, "상식 밖"),
        ("24", "숫자가 아니다"),
        (True, "bool 은 파이썬에서 int 지만 온도가 아니다"),
    ],
)
def test_temperature_outside_the_safe_range_is_refused_not_adjusted(temp, 왜):
    """범위 밖 온도는 **거절한다** — 조정하지 않는다. {왜}

    NOTE 전에는 16~30 으로 clamp 했다. 35도를 요청하면 30도가 나가는데 화면은 성공이라고
    답했다 — 요청한 값과 나간 값이 다른데 아무도 안 알려주는 자리였다.
    """
    with pytest.raises(AppException) as exc_info:
        build(temp=temp)

    assert exc_info.value.error_code == DeviceErrorCode.DASHBOARD_INVALID_CONTROL_PAYLOAD


@pytest.mark.parametrize(
    ("temp", "expected", "왜"),
    [
        (MIN_SAFE_TARGET_TEMP_C, 16, "하한 정각은 보낼 수 있다"),
        (MAX_SAFE_TARGET_TEMP_C, 30, "상한 정각도"),
        (24.4, 24, "IR 은 1℃ 격자라 반올림한다"),
        (29.6, 30, "반올림 결과가 상한이어도 된다 — 격자가 아니라 안전 한계로 잰다"),
    ],
)
def test_temperature_inside_the_range_is_rounded_to_the_ir_grid(temp, expected, 왜):
    """범위 안이면 정수로 반올림해 싣는다. {왜}"""
    assert build(temp=temp).payload["temp"] == expected


def test_the_automation_path_may_pass_bools():
    """자동 경로는 bool 을 준다 — 문자열만 받으면 그쪽이 못 쓴다."""
    assert build(power=True, swing=False).payload == {"power": True, "swing": False}
