from datetime import datetime, timezone
from uuid import UUID

import pytest

from app.core.adapters.inbound.dto.dashboard_request import ManualControlRequest
from app.core.application.control import ManualControlUsecase
from app.core.domain.models.device.device_command import DeviceCommand
from app.core.domain.models.device.enums.command_source import CommandSource
from app.core.domain.models.device.enums.command_status import CommandStatus
from app.core.domain.models.device.enums.command_type import CommandType
from app.core.ports.external.dashboard_auth import DashboardSession
from app.core.ports.contracts.dashboard import (
    ManualControlRecordsView,
    ManualControlTargetView,
)

# 식별자는 진짜 UUID 다 — 정본 포트가 엔티티(`DeviceCommand`, UUID 필드)를 받으므로
# "aircon-1" 같은 임의 문자열은 애초에 엔티티가 안 받는다. 그게 이번 전환이 산 타입 안전이다.
STORE_ID = UUID("019700ff-0000-7000-8000-0000000000a9")
AIRCON_ID = UUID("019700ff-0000-7000-8000-0000000000e9")
HUB_ID = UUID("019700ff-0000-7000-8000-0000000000b9")
IR_NODE_ID = UUID("019700ff-0000-7000-8000-0000000000c9")
MEMBER_ID = UUID("019700ff-0000-7000-8000-0000000000d9")
ISSUED_AT = datetime(2026, 8, 1, 3, 0, tzinfo=timezone.utc)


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
        command: DeviceCommand,
    ) -> ManualControlRecordsView:
        self.created_records.append((store_id, command))
        # 실 저장소는 명령 id 를 만들지 않고 엔티티 것을 그대로 쓴다 — 가짜도 그렇게 한다.
        # control_request_id 만 저장 없이 발급된다(어느 테이블에도 없다).
        return ManualControlRecordsView(
            control_request_id="control-request-1",
            command_id=str(command.id),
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
            aircon_id=str(AIRCON_ID),
            hub_id=str(HUB_ID),
            ir_node_id=str(IR_NODE_ID),
            hub_mac="hub-mac-1",
            ir_node_mac="node-mac-1",
        )
    )
    command_service = FakeCommandService()
    usecase = ManualControlUsecase(repo, repo, command_service, clock=lambda: ISSUED_AT)
    admin = DashboardSession(member_id=str(MEMBER_ID), email="admin@example.com", is_platform_admin=True)
    request = ManualControlRequest(
        aircon_id=str(AIRCON_ID),
        power="ON",
        mode="COOL",
        target_temp_c=24,
        fan="AUTO",
        swing="OFF",
    )

    result = await usecase.execute(str(STORE_ID), request, admin)

    assert result.control_request_id == "control-request-1"
    assert result.status == "PENDING"
    # 포트에 넘어간 것은 스칼라 넷이 아니라 엔티티 하나다.
    (recorded_store_id, command) = repo.created_records[0]
    assert len(repo.created_records) == 1
    assert recorded_store_id == str(STORE_ID)
    assert command.aircon_id == AIRCON_ID
    assert command.node_id == IR_NODE_ID
    assert command.hub_id == HUB_ID
    assert command.member_id == MEMBER_ID
    assert command.command_type is CommandType.IR_SEND
    assert command.source is CommandSource.MANUAL
    assert command.status is CommandStatus.PENDING
    assert command.sent_at is None  # 아직 안 나갔다 — 저장 제약 ck_device_commands_sent_at
    # `expires_at` 은 저장소가 DB 시계로 찍는다(clock 규약 §6) — 그래서 `ttl` 을 안 준다.
    assert command.expires_at is None
    assert command.created_at == ISSUED_AT
    # TG-140: payload는 펌웨어 계약대로 bool/uint (문자열 아님).
    # power ON→True, mode COOL→1, fan AUTO→0, swing OFF→False.
    assert command.payload == {"power": True, "mode": 1, "temp": 24, "fan": 0, "swing": False}
    # 응답의 command_id 는 엔티티가 발급한 식별자다 — 저장소가 따로 만들지 않는다.
    assert result.command_id == str(command.id)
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
    assert repo.sent_commands == [(str(command.id), 41)]


@pytest.mark.asyncio
async def test_manual_control_publishes_mac_not_uuid():
    """MQTT 계층은 MAC 기반이다 — 허브는 tempio/{자기 MAC}/commands를 구독하므로
    UUID로 발행하면 실허브/모커가 명령을 영원히 받지 못한다."""
    repo = FakeDashboardManualControlRepository(
        ManualControlTargetView(
            aircon_id=str(AIRCON_ID),
            hub_id=str(HUB_ID),
            ir_node_id=str(IR_NODE_ID),
            hub_mac="AA:BB:CC:DD:EE:01",
            ir_node_mac="AA:BB:CC:DD:EE:12",
        )
    )
    command_service = FakeCommandService()
    usecase = ManualControlUsecase(repo, repo, command_service)
    admin = DashboardSession(member_id=str(MEMBER_ID), email="admin@example.com", is_platform_admin=True)
    request = ManualControlRequest(aircon_id=str(AIRCON_ID), power="ON", mode="COOL")

    await usecase.execute(str(STORE_ID), request, admin)

    envelope = command_service.envelopes[0]
    assert envelope.hub_id == "AA:BB:CC:DD:EE:01"  # MQTT topic = MAC
    assert envelope.commands[0].target == "AA:BB:CC:DD:EE:12"  # BLE target = MAC


@pytest.mark.asyncio
async def test_manual_control_keeps_db_records_and_returns_failed_when_publish_fails():
    repo = FakeDashboardManualControlRepository(
        ManualControlTargetView(
            aircon_id=str(AIRCON_ID),
            hub_id=str(HUB_ID),
            ir_node_id=str(IR_NODE_ID),
            hub_mac="hub-mac-1",
            ir_node_mac="node-mac-1",
        )
    )
    usecase = ManualControlUsecase(repo, repo, FakeCommandService(should_fail=True))
    admin = DashboardSession(member_id=str(MEMBER_ID), email="admin@example.com", is_platform_admin=True)
    request = ManualControlRequest(aircon_id=str(AIRCON_ID), power="OFF")

    result = await usecase.execute(str(STORE_ID), request, admin)

    (_, command) = repo.created_records[0]
    assert result.control_request_id == "control-request-1"
    assert result.command_id == str(command.id)
    assert result.status == "FAILED"
    # raw 예외 메시지(str(exc))가 아니라 고정 사용자 사유만 저장한다
    assert repo.failed_commands == [(str(command.id), "허브로 명령을 전송하지 못했습니다")]


@pytest.mark.asyncio
async def test_manual_control_failure_reason_hides_raw_exception_but_logs_it(caplog):
    """raw 예외 메시지는 SQL 조각·내부 구현이 섞일 수 있으므로 DB(=FE 노출 경로)에
    저장하지 않는다. 대신 서버 로그에는 logger.exception으로 raw가 남아야 한다."""

    class SqlLeakCommandService(FakeCommandService):
        async def send_command(self, hub_id: str, commands: list) -> None:
            raise RuntimeError("insert into device_commands values ('leak')")

    repo = FakeDashboardManualControlRepository(
        ManualControlTargetView(
            aircon_id=str(AIRCON_ID),
            hub_id=str(HUB_ID),
            ir_node_id=str(IR_NODE_ID),
            hub_mac="hub-mac-1",
            ir_node_mac="node-mac-1",
        )
    )
    usecase = ManualControlUsecase(repo, repo, SqlLeakCommandService())
    admin = DashboardSession(member_id=str(MEMBER_ID), email="admin@example.com", is_platform_admin=True)
    request = ManualControlRequest(aircon_id=str(AIRCON_ID), power="OFF")

    import logging

    with caplog.at_level(logging.ERROR):
        result = await usecase.execute(str(STORE_ID), request, admin)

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
            aircon_id=str(AIRCON_ID),
            hub_id=str(HUB_ID),
            ir_node_id=str(IR_NODE_ID),
            hub_mac="hub-mac-1",
            ir_node_mac="node-mac-1",
        )
    )
    usecase = ManualControlUsecase(repo, repo, FakeCommandService())
    admin = DashboardSession(member_id=str(MEMBER_ID), email="admin@example.com", is_platform_admin=True)
    request = ManualControlRequest(aircon_id=str(AIRCON_ID), power="INVALID")

    from app.common.error import AppException, DeviceErrorCode

    with pytest.raises(AppException) as exc_info:
        await usecase.execute(str(STORE_ID), request, admin)

    assert exc_info.value.error_code == DeviceErrorCode.DASHBOARD_INVALID_CONTROL_PAYLOAD


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "control_request",
    [
        ManualControlRequest(aircon_id=str(AIRCON_ID), power="ON", fan="TURBO"),
        ManualControlRequest(aircon_id=str(AIRCON_ID), power="ON", swing="DIAGONAL"),
    ],
)
async def test_manual_control_rejects_invalid_fan_or_swing_values(control_request):
    repo = FakeDashboardManualControlRepository(
        ManualControlTargetView(
            aircon_id=str(AIRCON_ID),
            hub_id=str(HUB_ID),
            ir_node_id=str(IR_NODE_ID),
            hub_mac="hub-mac-1",
            ir_node_mac="node-mac-1",
        )
    )
    usecase = ManualControlUsecase(repo, repo, FakeCommandService())
    admin = DashboardSession(member_id=str(MEMBER_ID), email="admin@example.com", is_platform_admin=True)

    from app.common.error import AppException, DeviceErrorCode

    with pytest.raises(AppException) as exc_info:
        await usecase.execute(str(STORE_ID), control_request, admin)

    assert exc_info.value.error_code == DeviceErrorCode.DASHBOARD_INVALID_CONTROL_PAYLOAD
