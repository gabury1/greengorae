"""설정 명령 Vo 여섯 — 종류 · 대상 노드 · 검증된 본문을 안다. 새 설정은 Vo 하나를 더하면 끝난다."""

import pytest

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device.enums import CommandType
from app.core.domain.models.device.values.device_setting import (
    HubStatus,
    NodeTest,
    ResetHub,
    ResetNode,
    SetInterval,
    SetProtocol,
)

NODE = "9E:1F:00:00:0D:01"


@pytest.mark.parametrize(
    ("setting", "command_type", "node_mac", "payload"),
    [
        (SetInterval(node_mac=NODE, interval_sec=60), CommandType.SET_INTERVAL, NODE, {"interval_sec": 60}),
        (NodeTest(node_mac=NODE, led=True), CommandType.TEST, NODE, {"led": True}),
        (ResetNode(node_mac=NODE), CommandType.NODE_RESET, NODE, {}),
        (ResetHub(), CommandType.HUB_RESTART, None, {}),
        (HubStatus(), CommandType.HUB_STATUS, None, {}),
    ],
)
def test_each_setting_knows_its_kind_target_and_payload(setting, command_type, node_mac, payload) -> None:
    assert (setting.command_type, setting.node_mac, setting.payload()) == (command_type, node_mac, payload)


@pytest.mark.parametrize(
    ("protocol", "decode_type"),
    [
        ("TCL112AC", 57),
        ("SAMSUNG_AC", 46),
        ("LG", 10),
        ("LG2", 51),
        ("DAIKIN", 16),
        ("COOLIX", 15),
        ("HAIER_AC", 38),
        ("MITSUBISHI_AC", 20),
        ("GREE", 24),
    ],
)
def test_set_protocol_carries_the_decode_type_the_hub_needs(protocol: str, decode_type: int) -> None:
    # 숫자는 허브 펌웨어(IRremoteESP8266)가 읽는 decode_type 이다. 바뀌면 허브가 다른 프로토콜로 쏜다.
    setting = SetProtocol(node_mac=NODE, protocol=protocol)
    assert setting.command_type is CommandType.SET_PROTOCOL
    assert setting.payload() == {"protocol": protocol, "decode_type": decode_type}


@pytest.mark.parametrize("interval_sec", [4, 3601])
def test_an_interval_out_of_range_is_refused(interval_sec: int) -> None:
    with pytest.raises(AppException) as exc:
        SetInterval(node_mac=NODE, interval_sec=interval_sec).payload()
    assert exc.value.error_code is DeviceErrorCode.INTERVAL_OUT_OF_RANGE


@pytest.mark.parametrize("interval_sec", [5, 3600])
def test_the_interval_bounds_themselves_are_allowed(interval_sec: int) -> None:
    assert SetInterval(node_mac=NODE, interval_sec=interval_sec).payload() == {"interval_sec": interval_sec}


def test_an_unknown_protocol_is_refused() -> None:
    with pytest.raises(AppException) as exc:
        SetProtocol(node_mac=NODE, protocol="NOPE").payload()
    assert exc.value.error_code is DeviceErrorCode.UNSUPPORTED_PROTOCOL
