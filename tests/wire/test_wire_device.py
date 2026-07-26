"""device_router 9개 엔드포인트의 wire 스냅샷.

device 라우터는 `response_model` 선언이 **0개**다(9개 전부). 즉 이 9개 응답 형태를
붙잡아 두는 타입 계약이 코드 어디에도 없고, 여기 스냅샷이 유일한 그물이다.
"""

from __future__ import annotations

from app.common.dependencies import (
    get_command_service,
    get_hub_status_usecase,
    get_report_service,
    get_reset_hub_usecase,
    get_reset_node_usecase,
    get_set_interval_usecase,
    get_set_protocol_usecase,
    get_test_usecase,
)
from app.core.domain.models.record import CommandLog, SensorReportRecord
from app.core.ports.contracts.command import Command

from tests.wire.conftest import (
    DT_ISO,
    HUB_ID,
    SENSOR_NODE_ID,
    assert_wire,
    astub,
    bind,
)

HUB_MAC = "AA:BB:CC:DD:EE:01"
NODE_MAC = "AA:BB:CC:DD:EE:11"


class StubReportService:
    def __init__(self, history):
        self.history = history
        self.calls: list[int] = []

    def get_history(self, limit: int = 100):
        self.calls.append(limit)
        return self.history


class StubCommandService:
    """send_command(async)와 get_command_logs(sync)를 함께 갖는 서비스 대역."""

    def __init__(self, logs=None):
        self.logs = logs or []
        self.sent: list[tuple] = []

    async def send_command(self, hub_id: str, commands: list):
        self.sent.append((hub_id, commands))
        return 1

    def get_command_logs(self, hub_id: str, limit: int = 50):
        return self.logs


def test_wire_device_reports(wire_app, client):
    bind(
        wire_app,
        get_report_service,
        StubReportService(
            [
                SensorReportRecord(
                    id=1,
                    hub_id=HUB_MAC,
                    node_id=NODE_MAC,
                    node_type="SENSOR_NODE",
                    temperature=25.5,
                    humidity=48.0,
                    lux=None,
                    battery_voltage=3.7,
                    ble_rssi=-60,
                    wifi_rssi=-52,
                    free_heap=120000,
                    uptime_ms=987654,
                    timestamp=DT_ISO,
                )
            ]
        ),
    )

    response = client.get("/api/v1/devices/reports")

    assert_wire("device_reports", response)


def test_wire_device_send_command_json_is_rejected(wire_app, client):
    """⚠️ 이 엔드포인트는 **성공 응답에 도달할 수 없다** — 스냅샷할 수 있는 건 실패뿐이다.

    라우터 시그니처가 `commands: list`(bare list, BaseModel 아님)라서 FastAPI가 이걸
    JSON body가 아니라 **multipart/form-data 필드**로 해석한다(openapi.json의
    requestBody가 multipart/form-data 단독인 것으로 확인). 그래서:
      - JSON을 보내면 폼 파싱에 실패해 422 "body.commands: Field required"
      - 폼으로 보내면 FastAPI 내부가 값을 UploadFile로 가정해 500
    고치려면 `commands: list[Command]`처럼 pydantic 타입을 주거나 Body(...)를 붙여야
    한다. 지금 상태를 있는 그대로 박제해둔다.
    """
    bind(wire_app, get_command_service, StubCommandService())

    response = client.post(
        f"/api/v1/devices/hubs/{HUB_MAC}/command",
        json={"commands": [{"target": NODE_MAC, "type": "IR_SEND", "payload": {"power": True}}]},
    )

    assert_wire("device_send_command_json_rejected", response, status_code=422)


def test_wire_device_send_command_form_crashes(wire_app, client):
    """위 docstring의 나머지 절반 — 폼으로 보내면 500 envelope이 나간다."""
    bind(wire_app, get_command_service, StubCommandService())

    response = client.post(
        f"/api/v1/devices/hubs/{HUB_MAC}/command",
        data={"commands": ['{"target": "AA:BB:CC:DD:EE:11", "type": "IR_SEND"}']},
    )

    assert_wire("device_send_command_form_crashes", response, status_code=500)


def test_wire_device_request_hub_status(wire_app, client):
    astub(wire_app, get_hub_status_usecase, None)

    response = client.post(f"/api/v1/devices/hubs/{HUB_MAC}/status")

    assert_wire("device_request_hub_status", response)


def test_wire_device_command_history(wire_app, client):
    bind(
        wire_app,
        get_command_service,
        StubCommandService(
            logs=[
                CommandLog(
                    id=7,
                    cmd_id=42,
                    hub_id=HUB_MAC,
                    target=NODE_MAC,
                    type="IR_SEND",
                    payload='{"power": true, "temp": 24}',
                    status="acked",
                    created_at=DT_ISO,
                    acked_at=DT_ISO,
                )
            ]
        ),
    )

    response = client.get(f"/api/v1/devices/hubs/{HUB_MAC}/commands")

    assert_wire("device_command_history", response)


def test_wire_device_send_test(wire_app, client):
    astub(wire_app, get_test_usecase, Command(target=NODE_MAC, type="TEST", payload={"led": True}, cmd_id=42))

    response = client.post(f"/api/v1/devices/hubs/{HUB_MAC}/test?target={NODE_MAC}&led=true")

    # 라우터가 손으로 조립하는 dict — cmd_id/target/led만 에코백한다(Command 전체가 아님).
    assert_wire("device_send_test", response)


def test_wire_device_set_protocol(wire_app, client):
    astub(wire_app, get_set_protocol_usecase, {"cmd_id": 42})

    response = client.post(
        f"/api/v1/devices/hubs/{HUB_MAC}/nodes/{NODE_MAC}/set-protocol",
        json={"protocol": "TCL112AC"},
    )

    assert_wire("device_set_protocol", response)


def test_wire_device_set_interval(wire_app, client):
    astub(wire_app, get_set_interval_usecase, {"cmd_id": 43})

    response = client.post(
        f"/api/v1/devices/hubs/{HUB_MAC}/nodes/{NODE_MAC}/set-interval",
        json={"interval_sec": 60},
    )

    assert_wire("device_set_interval", response)


def test_wire_device_reset_node(wire_app, client):
    astub(wire_app, get_reset_node_usecase, {"cmd_id": 44})

    response = client.post(f"/api/v1/devices/hubs/{HUB_MAC}/nodes/{NODE_MAC}/reset")

    assert_wire("device_reset_node", response)


def test_wire_device_reset_hub(wire_app, client):
    astub(wire_app, get_reset_hub_usecase, {"cmd_id": 45})

    response = client.post(f"/api/v1/devices/hubs/{HUB_MAC}/reset")

    assert_wire("device_reset_hub", response)


# ── 에러 응답 ────────────────────────────────────────────────────────────────


def test_wire_device_set_interval_validation_error(wire_app, client):
    # interval_sec은 5~3600 — 범위 밖은 422 envelope으로 떨어진다.
    astub(wire_app, get_set_interval_usecase, {"cmd_id": 46})

    response = client.post(
        f"/api/v1/devices/hubs/{HUB_ID}/nodes/{SENSOR_NODE_ID}/set-interval",
        json={"interval_sec": 1},
    )

    assert_wire("device_set_interval_validation_error", response, status_code=422)
