import pytest

from app.core.adapters.inbound.dto.dashboard_request import ManualControlRequest
from app.core.application.control import ManualControlUsecase
from app.core.ports.external.dashboard_auth import DashboardSession
from app.core.ports.contracts.dashboard import (
    ManualControlRecordsView,
    ManualControlTargetView,
)


class FakeDashboardManualControlRepository:
    """같은 가짜가 정본 포트(레코드 생성·상태 갱신)와 조회 포트(대상 조회)를 함께 만족한다 —
    유스케이스에 같은 객체를 repo·queries 두 자리에 넣는다."""

    def __init__(self, target: ManualControlTargetView | None):
        self.target = target
        self.created_records = []
        self.failed_commands = []
        self.sent_commands = []

    def get_dashboard_manual_control_target(
        self,
        store_id: str,
        aircon_id: str,
    ) -> ManualControlTargetView | None:
        return self.target

    def create_dashboard_manual_control_records(
        self,
        store_id: str,
        aircon_id: str,
        member_id: str,
        payload: dict,
    ) -> ManualControlRecordsView:
        self.created_records.append((store_id, aircon_id, member_id, payload))
        return ManualControlRecordsView(
            control_request_id="control-request-1",
            command_id="device-command-1",
        )

    def mark_dashboard_device_command_failed(
        self,
        command_id: str,
        error_message: str,
    ) -> None:
        self.failed_commands.append((command_id, error_message))

    def mark_dashboard_device_command_sent(
        self,
        command_id: str,
        mqtt_cmd_id: int,
    ) -> None:
        self.sent_commands.append((command_id, mqtt_cmd_id))


class FakeCommandService:
    def __init__(self, should_fail: bool = False):
        self.should_fail = should_fail
        self.envelopes = []
        self.next_cmd_id = 41

    async def send_command(self, hub_id: str, commands: list) -> None:
        for command in commands:
            if command.cmd_id == 0:
                command.cmd_id = self.next_cmd_id
                self.next_cmd_id += 1
        envelope = type("Envelope", (), {"hub_id": hub_id, "commands": commands})
        self.envelopes.append(envelope)
        if self.should_fail:
            raise RuntimeError("mqtt publish failed")


@pytest.mark.asyncio
async def test_manual_control_records_request_and_publishes_existing_ir_send_command():
    repo = FakeDashboardManualControlRepository(
        ManualControlTargetView(
            aircon_id="aircon-1",
            hub_id="hub-1",
            ir_node_id="node-1",
            hub_mac="hub-mac-1",
            ir_node_mac="node-mac-1",
        )
    )
    command_service = FakeCommandService()
    usecase = ManualControlUsecase(repo, repo, command_service)
    admin = DashboardSession(member_id="member-1", email="admin@example.com", is_platform_admin=True)
    request = ManualControlRequest(
        aircon_id="aircon-1",
        power="ON",
        mode="COOL",
        target_temp_c=24,
        fan="AUTO",
        swing="OFF",
    )

    result = await usecase.execute("store-1", request, admin)

    assert result.control_request_id == "control-request-1"
    assert result.command_id == "device-command-1"
    assert result.status == "PENDING"
    # TG-140: payload는 펌웨어 계약대로 bool/uint (문자열 아님).
    # power ON→True, mode COOL→1, fan AUTO→0, swing OFF→False.
    assert repo.created_records == [
        (
            "store-1",
            "aircon-1",
            "member-1",
            {"power": True, "mode": 1, "temp": 24, "fan": 0, "swing": False},
        )
    ]
    assert len(command_service.envelopes) == 1
    envelope = command_service.envelopes[0]
    assert envelope.hub_id == "hub-mac-1"
    assert len(envelope.commands) == 1
    assert envelope.commands[0].target == "node-mac-1"
    assert envelope.commands[0].type == "IR_SEND"
    assert envelope.commands[0].cmd_id == 41
    # TG-140: 펌웨어 계약(bool/uint)으로 직렬화된 payload
    assert envelope.commands[0].payload == {
        "power": True,
        "mode": 1,
        "temp": 24,
        "fan": 0,
        "swing": False,
    }
    assert repo.sent_commands == [("device-command-1", 41)]


@pytest.mark.asyncio
async def test_manual_control_publishes_mac_not_uuid():
    """MQTT 계층은 MAC 기반이다 — 허브는 tempio/{자기 MAC}/commands를 구독하므로
    UUID로 발행하면 실허브/모커가 명령을 영원히 받지 못한다."""
    repo = FakeDashboardManualControlRepository(
        ManualControlTargetView(
            aircon_id="aircon-1",
            hub_id="hub-uuid-1",
            ir_node_id="node-uuid-1",
            hub_mac="AA:BB:CC:DD:EE:01",
            ir_node_mac="AA:BB:CC:DD:EE:12",
        )
    )
    command_service = FakeCommandService()
    usecase = ManualControlUsecase(repo, repo, command_service)
    admin = DashboardSession(member_id="member-1", email="admin@example.com", is_platform_admin=True)
    request = ManualControlRequest(aircon_id="aircon-1", power="ON", mode="COOL")

    await usecase.execute("store-1", request, admin)

    envelope = command_service.envelopes[0]
    assert envelope.hub_id == "AA:BB:CC:DD:EE:01"  # MQTT topic = MAC
    assert envelope.commands[0].target == "AA:BB:CC:DD:EE:12"  # BLE target = MAC


@pytest.mark.asyncio
async def test_manual_control_keeps_db_records_and_returns_failed_when_publish_fails():
    repo = FakeDashboardManualControlRepository(
        ManualControlTargetView(
            aircon_id="aircon-1",
            hub_id="hub-1",
            ir_node_id="node-1",
            hub_mac="hub-mac-1",
            ir_node_mac="node-mac-1",
        )
    )
    usecase = ManualControlUsecase(repo, repo, FakeCommandService(should_fail=True))
    admin = DashboardSession(member_id="member-1", email="admin@example.com", is_platform_admin=True)
    request = ManualControlRequest(aircon_id="aircon-1", power="OFF")

    result = await usecase.execute("store-1", request, admin)

    assert result.control_request_id == "control-request-1"
    assert result.command_id == "device-command-1"
    assert result.status == "FAILED"
    # raw 예외 메시지(str(exc))가 아니라 고정 사용자 사유만 저장한다
    assert repo.failed_commands == [("device-command-1", "허브로 명령을 전송하지 못했습니다")]


@pytest.mark.asyncio
async def test_manual_control_failure_reason_hides_raw_exception_but_logs_it(caplog):
    """raw 예외 메시지는 SQL 조각·내부 구현이 섞일 수 있으므로 DB(=FE 노출 경로)에
    저장하지 않는다. 대신 서버 로그에는 logger.exception으로 raw가 남아야 한다."""

    class SqlLeakCommandService(FakeCommandService):
        async def send_command(self, hub_id: str, commands: list) -> None:
            raise RuntimeError("insert into device_commands values ('leak')")

    repo = FakeDashboardManualControlRepository(
        ManualControlTargetView(
            aircon_id="aircon-1",
            hub_id="hub-1",
            ir_node_id="node-1",
            hub_mac="hub-mac-1",
            ir_node_mac="node-mac-1",
        )
    )
    usecase = ManualControlUsecase(repo, repo, SqlLeakCommandService())
    admin = DashboardSession(member_id="member-1", email="admin@example.com", is_platform_admin=True)
    request = ManualControlRequest(aircon_id="aircon-1", power="OFF")

    import logging

    with caplog.at_level(logging.ERROR):
        result = await usecase.execute("store-1", request, admin)

    assert result.status == "FAILED"
    _, stored_reason = repo.failed_commands[0]
    assert stored_reason == "허브로 명령을 전송하지 못했습니다"
    assert "insert into" not in stored_reason
    # raw 예외는 서버 로그에만 남는다 (exc_info 포함)
    assert "insert into device_commands values ('leak')" in caplog.text


@pytest.mark.asyncio
async def test_manual_control_rejects_invalid_payload_with_dashboard_400_error():
    repo = FakeDashboardManualControlRepository(
        ManualControlTargetView(
            aircon_id="aircon-1",
            hub_id="hub-1",
            ir_node_id="node-1",
            hub_mac="hub-mac-1",
            ir_node_mac="node-mac-1",
        )
    )
    usecase = ManualControlUsecase(repo, repo, FakeCommandService())
    admin = DashboardSession(member_id="member-1", email="admin@example.com", is_platform_admin=True)
    request = ManualControlRequest(aircon_id="aircon-1", power="INVALID")

    from app.common.error import AppException, DeviceErrorCode

    with pytest.raises(AppException) as exc_info:
        await usecase.execute("store-1", request, admin)

    assert exc_info.value.error_code == DeviceErrorCode.DASHBOARD_INVALID_CONTROL_PAYLOAD


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "control_request",
    [
        ManualControlRequest(aircon_id="aircon-1", power="ON", fan="TURBO"),
        ManualControlRequest(aircon_id="aircon-1", power="ON", swing="DIAGONAL"),
    ],
)
async def test_manual_control_rejects_invalid_fan_or_swing_values(control_request):
    repo = FakeDashboardManualControlRepository(
        ManualControlTargetView(
            aircon_id="aircon-1",
            hub_id="hub-1",
            ir_node_id="node-1",
            hub_mac="hub-mac-1",
            ir_node_mac="node-mac-1",
        )
    )
    usecase = ManualControlUsecase(repo, repo, FakeCommandService())
    admin = DashboardSession(member_id="member-1", email="admin@example.com", is_platform_admin=True)

    from app.common.error import AppException, DeviceErrorCode

    with pytest.raises(AppException) as exc_info:
        await usecase.execute("store-1", control_request, admin)

    assert exc_info.value.error_code == DeviceErrorCode.DASHBOARD_INVALID_CONTROL_PAYLOAD
