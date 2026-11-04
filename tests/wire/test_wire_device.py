"""device_router 8개 엔드포인트의 wire 스냅샷.

device 라우터는 `response_model` 선언이 **0개**다. 즉 이 응답 형태를 붙잡아 두는 타입 계약이
코드 어디에도 없고, 여기 스냅샷이 유일한 그물이다. 설정 경로 여섯은 모두
`SendDeviceSettingUsecase` 하나를 부르고, 경로마다 다른 것은 세우는 설정 Vo 뿐이다.
"""

from __future__ import annotations

from uuid import UUID

from app.common.dependencies import (
    get_hub_command_logs_usecase,
    get_send_device_setting_usecase,
)
from app.core.application.device.result.command_issued_result import CommandIssuedResult
from app.core.application.device.result.command_log_result import CommandLogResult
from app.core.domain.models.device.device_command import DeviceCommand
from app.core.domain.models.device.enums import CommandSource, CommandStatus, CommandType
from app.core.domain.models.device.values.device_setting import (
    HubStatus,
    NodeTest,
    ResetHub,
    ResetNode,
    SetInterval,
    SetProtocol,
)

from tests.wire.conftest import (
    DT,
    HUB_ID,
    MEMBER_ID,
    SENSOR_NODE_ID,
    assert_wire,
    astub,
    stub,
)

HUB_MAC = "AA:BB:CC:DD:EE:01"
NODE_MAC = "AA:BB:CC:DD:EE:11"


def setting_sent(usecase) -> object:
    """대역이 받은 설정 Vo. 라우터가 경로를 맞는 Vo 로 옮겼는지 본다."""
    [(args, _kwargs)] = usecase.calls
    _admin, hub_id, setting = args
    assert hub_id == UUID(HUB_ID)
    return setting


def test_wire_device_request_hub_status(wire_app, client):
    usecase = astub(wire_app, get_send_device_setting_usecase, CommandIssuedResult(cmd_id=41))

    response = client.post(f"/api/v1/devices/hubs/{HUB_ID}/status")

    # 상태는 MQTT 보고로 따로 온다 — 응답 본문은 비어 있다.
    assert_wire("device_request_hub_status", response)
    assert setting_sent(usecase) == HubStatus()


def test_wire_device_command_history(wire_app, client):
    # 허브 명령 로그는 매장 명령 로그와 같은 Result 모양이다. 설정 명령은 에어컨이 없어 매장 로그에
    # 안 잡히므로, 스냅샷도 설정 명령 한 건으로 박는다.
    stub(
        wire_app,
        get_hub_command_logs_usecase,
        [
            CommandLogResult.of(
                DeviceCommand(
                    id=UUID("019700aa-0000-7000-8000-0000000000c1"),
                    node_id=UUID(SENSOR_NODE_ID),
                    hub_id=UUID(HUB_ID),
                    member_id=UUID(MEMBER_ID),
                    command_type=CommandType.SET_INTERVAL,
                    payload={"interval_sec": 60},
                    source=CommandSource.MANUAL,
                    status=CommandStatus.ACKED,
                    sent_at=DT,
                    acked_at=DT,
                    created_at=DT,
                    cmd_id=42,
                ),
                now=DT,
            )
        ],
    )

    response = client.get(f"/api/v1/devices/hubs/{HUB_ID}/commands")

    assert_wire("device_command_history", response)


def test_wire_device_send_test(wire_app, client):
    usecase = astub(wire_app, get_send_device_setting_usecase, CommandIssuedResult(cmd_id=42))

    response = client.post(f"/api/v1/devices/hubs/{HUB_ID}/test?target={NODE_MAC}&led=true")

    # 요청이 쿼리 파라미터라 라우터가 겨냥한 값을 응답에 되돌려 준다. 세 키가 외부 계약이다.
    assert_wire("device_send_test", response)
    assert setting_sent(usecase) == NodeTest(node_mac=NODE_MAC, led=True)


def test_wire_device_set_protocol(wire_app, client):
    usecase = astub(wire_app, get_send_device_setting_usecase, CommandIssuedResult(cmd_id=42))

    response = client.post(
        f"/api/v1/devices/hubs/{HUB_ID}/nodes/{NODE_MAC}/set-protocol",
        json={"protocol": "TCL112AC"},
    )

    assert_wire("device_set_protocol", response)
    assert setting_sent(usecase) == SetProtocol(node_mac=NODE_MAC, protocol="TCL112AC")


def test_wire_device_set_interval(wire_app, client):
    usecase = astub(wire_app, get_send_device_setting_usecase, CommandIssuedResult(cmd_id=43))

    response = client.post(
        f"/api/v1/devices/hubs/{HUB_ID}/nodes/{NODE_MAC}/set-interval",
        json={"interval_sec": 60},
    )

    assert_wire("device_set_interval", response)
    assert setting_sent(usecase) == SetInterval(node_mac=NODE_MAC, interval_sec=60)


def test_wire_device_reset_node(wire_app, client):
    usecase = astub(wire_app, get_send_device_setting_usecase, CommandIssuedResult(cmd_id=44))

    response = client.post(f"/api/v1/devices/hubs/{HUB_ID}/nodes/{NODE_MAC}/reset")

    assert_wire("device_reset_node", response)
    assert setting_sent(usecase) == ResetNode(node_mac=NODE_MAC)


def test_wire_device_reset_hub(wire_app, client):
    usecase = astub(wire_app, get_send_device_setting_usecase, CommandIssuedResult(cmd_id=45))

    response = client.post(f"/api/v1/devices/hubs/{HUB_ID}/reset")

    assert_wire("device_reset_hub", response)
    assert setting_sent(usecase) == ResetHub()


# ── 에러 응답 ────────────────────────────────────────────────────────────────


def test_wire_device_set_interval_validation_error(wire_app, client):
    # interval_sec은 5~3600 — 범위 밖은 422 envelope으로 떨어진다.
    usecase = astub(wire_app, get_send_device_setting_usecase, CommandIssuedResult(cmd_id=46))

    response = client.post(
        f"/api/v1/devices/hubs/{HUB_ID}/nodes/{SENSOR_NODE_ID}/set-interval",
        json={"interval_sec": 1},
    )

    assert_wire("device_set_interval_validation_error", response, status_code=422)
    assert usecase.calls == []


def test_wire_device_hub_given_as_mac_is_rejected(wire_app, client):
    # 장치 경로의 허브는 UUID 하나로만 받는다. MAC 이 오면 유즈케이스에 닿기 전에 422 로 막는다.
    usecase = astub(wire_app, get_send_device_setting_usecase, CommandIssuedResult(cmd_id=41))

    response = client.post(f"/api/v1/devices/hubs/{HUB_MAC}/status")

    assert response.status_code == 422
    assert usecase.calls == []


def test_wire_device_raw_command_route_is_gone(wire_app, client):
    # 날 명령을 그대로 허브로 쏘던 경로는 없앴다. 명령은 전부 기록된 행에서 나간다.
    response = client.post(f"/api/v1/devices/hubs/{HUB_ID}/command", json={"commands": []})

    assert response.status_code in (404, 405)


def test_wire_device_supported_protocols(wire_app, client):
    # 대역이 없다 — 이 라우트는 도메인 상수(`AirconProtocol`)를 바로 읽는다.
    # 스냅샷이 곧 "화면 드롭다운에 무엇이 뜨나" 의 박제다.
    response = client.get("/api/v1/devices/protocols")

    assert response.status_code == 200
    assert_wire("device_supported_protocols", response)
