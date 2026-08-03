from datetime import datetime, timezone
from uuid import UUID

import pytest

from app.common.error import AppException, DeviceErrorCode
from app.core.application.control import ManualControlUsecase
from app.core.domain.models.control import MAX_SAFE_TARGET_TEMP_C, MIN_SAFE_TARGET_TEMP_C
from app.core.domain.models.device.device_command import DeviceCommand
from app.core.domain.models.device.enums.command_source import CommandSource
from app.core.domain.models.device.enums.command_status import CommandStatus
from app.core.domain.models.device.enums.command_type import CommandType
from app.core.ports.external.dashboard_auth import DashboardSession
from app.core.ports.contracts.dashboard import (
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


def reachable_target(**overrides) -> ManualControlTargetView:
    """명령을 보낼 수 있는 대상 — **조회는 상태를 걸러 주지 않는다.**

    상태 필드가 여기 다 실리는 이유는 실제 조회가 그렇게 주기 때문이다(매장 경계만 걸고
    나머지는 값으로 나른다). 대역이 미리 걸러 주면 "쏠 수 있는지는 유즈케이스가 판정한다"는
    계약이 초록 뒤에 숨는다 — 판정을 지워도 통과한다.
    """
    data = {
        "aircon_id": str(AIRCON_ID),
        "aircon_status": "ACTIVE",
        "ir_node_id": str(IR_NODE_ID),
        "ir_node_status": "ONLINE",
        "ir_node_mac": "node-mac-1",
        "hub_id": str(HUB_ID),
        "hub_status": "ONLINE",
        "hub_mac": "hub-mac-1",
    }
    data.update(overrides)
    return ManualControlTargetView(**data)


def command_args(**overrides) -> dict:
    """`execute` 가 받는 낱개 값들.

    전 판본은 어댑터 DTO(`ManualControlRequest`)를 세워 통째로 넘겼는데, 그러면 응용층
    테스트가 채널의 입력 모양에 묶인다 — 지금 유즈케이스는 낱개로 받으므로 그 DTO 를
    여기서 알 이유가 없다. 라우터가 푸는 것과 같은 모양이다.
    """
    return {"aircon_id": str(AIRCON_ID), **overrides}


class FakeDashboardManualControlRepository:
    """같은 가짜가 정본 포트(레코드 생성·상태 갱신)와 조회 포트(대상 조회)를 함께 만족한다 —
    유스케이스에 같은 객체를 repo·queries 두 자리에 넣는다."""

    def __init__(self, target: ManualControlTargetView | None):
        self.target = target
        self.created_records = []
        self.issued: dict[str, DeviceCommand] = {}
        self.failed_commands = []
        self.sent_commands = []

    def get_manual_control_target(
        self,
        store_id: str,
        aircon_id: str,
    ) -> ManualControlTargetView | None:
        return self.target

    def create(self, command: DeviceCommand) -> DeviceCommand:
        # 저장 시점의 상태를 따로 남긴다 — 아래 U 대역이 같은 객체를 고치므로,
        # 흐름이 끝난 뒤에는 "태어날 때 PENDING 이었나"를 그 객체로 볼 수 없다.
        self.created_records.append((command,))
        self.issued[str(command.id)] = command
        self.status_at_issue = command.status
        self.sent_at_at_issue = command.sent_at
        self.payload_at_issue = dict(command.payload)
        # 실 저장소는 명령 id 를 만들지 않고 엔티티 것을 그대로 쓴다 — 가짜도 그렇게 한다.
        # control_request_id 만 저장 없이 발급된다(어느 테이블에도 없다).
        # 실 저장소는 RETURNING 행으로 재구성해 돌려준다 — 대역은 같은 객체를 준다.
        return command

    def update(self, command_id, mutate) -> DeviceCommand:
        """정본 U 대역 — **엔티티에 콜백을 실제로 먹인다.**

        전 판의 `mark_failed` 대역은 인자를 리스트에 담기만 해서, 어댑터가 종착 방어를
        안 걸어도 이 테스트가 초록이었다. 여기서 엔티티를 거치게 해야 `DeviceCommand.fail`
        의 거절(`COMMAND_TRANSITION_FORBIDDEN`)이 유스케이스까지 도달한다.
        """
        command = self.issued[str(command_id)]
        before = command.status
        mutate(command)
        if command.status is CommandStatus.FAILED and before is not CommandStatus.FAILED:
            self.failed_commands.append((str(command_id), command.error_message))
        if command.status is CommandStatus.SENT and before is not CommandStatus.SENT:
            self.sent_commands.append((str(command_id), command.payload.get("mqtt_cmd_id")))
        return command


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
        reachable_target()
    )
    command_service = FakeCommandService()
    usecase = ManualControlUsecase(repo, repo, command_service, clock=lambda: ISSUED_AT)
    admin = DashboardSession(member_id=str(MEMBER_ID), email="admin@example.com", is_platform_admin=True)
    request = command_args(
        power="ON",
        mode="COOL",
        target_temp_c=24,
        fan="AUTO",
        swing="OFF",
    )

    result = await usecase.execute(store_id=str(STORE_ID), admin=admin, **request)

    # 상관관계 id 는 이제 usecase 가 만든다 — 저장소가 아니라 응용 층 값이라 여기선
    # "발급됐다"만 잰다(어느 테이블에도 안 들어가는 값이다).
    assert result.control_request_id
    assert result.status == "PENDING"
    # 포트에 넘어간 것은 스칼라 넷이 아니라 엔티티 하나다.
    # 포트에 넘어가는 것은 엔티티 하나뿐이다 — `store_id` 인자는 걷혔다
    # (`device_commands` 에 그 컬럼이 없고 저장에 안 쓰였다).
    (command,) = repo.created_records[0]
    assert len(repo.created_records) == 1
    assert command.aircon_id == AIRCON_ID
    assert command.node_id == IR_NODE_ID
    assert command.hub_id == HUB_ID
    assert command.member_id == MEMBER_ID
    assert command.command_type is CommandType.IR_SEND
    assert command.source is CommandSource.MANUAL
    # 저장 시점에는 PENDING 이고 아직 안 나갔다 — 저장 제약 ck_device_commands_sent_at.
    assert repo.status_at_issue is CommandStatus.PENDING
    assert repo.sent_at_at_issue is None
    # 발행이 성공했으므로 그 뒤 정본 U 가 같은 엔티티를 SENT 로 옮겼다.
    assert command.status is CommandStatus.SENT
    assert command.sent_at == ISSUED_AT
    # `expires_at` 은 저장소가 DB 시계로 찍는다(clock 규약 §6) — 그래서 `ttl` 을 안 준다.
    assert command.expires_at is None
    assert command.created_at == ISSUED_AT
    # TG-140: payload는 펌웨어 계약대로 bool/uint (문자열 아님).
    # power ON→True, mode COOL→1, fan AUTO→0, swing OFF→False.
    assert repo.payload_at_issue == {"power": True, "mode": 1, "temp": 24, "fan": 0, "swing": False}
    # 전송이 기록되면서 브로커가 준 번호가 한 칸 덧붙는다 — ACK 가 이 명령을 되찾는 열쇠다.
    assert command.payload == {**repo.payload_at_issue, "mqtt_cmd_id": 41}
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
        reachable_target(hub_mac="AA:BB:CC:DD:EE:01", ir_node_mac="AA:BB:CC:DD:EE:12")
    )
    command_service = FakeCommandService()
    usecase = ManualControlUsecase(repo, repo, command_service)
    admin = DashboardSession(member_id=str(MEMBER_ID), email="admin@example.com", is_platform_admin=True)
    request = command_args(power="ON", mode="COOL")

    await usecase.execute(store_id=str(STORE_ID), admin=admin, **request)

    envelope = command_service.envelopes[0]
    assert envelope.hub_id == "AA:BB:CC:DD:EE:01"  # MQTT topic = MAC
    assert envelope.commands[0].target == "AA:BB:CC:DD:EE:12"  # BLE target = MAC


@pytest.mark.asyncio
async def test_manual_control_keeps_db_records_and_returns_failed_when_publish_fails():
    repo = FakeDashboardManualControlRepository(
        reachable_target()
    )
    usecase = ManualControlUsecase(repo, repo, FakeCommandService(should_fail=True))
    admin = DashboardSession(member_id=str(MEMBER_ID), email="admin@example.com", is_platform_admin=True)
    request = command_args(power="OFF")

    result = await usecase.execute(store_id=str(STORE_ID), admin=admin, **request)

    (command,) = repo.created_records[0]
    # 상관관계 id 는 이제 usecase 가 만든다 — 저장소가 아니라 응용 층 값이라 여기선
    # "발급됐다"만 잰다(어느 테이블에도 안 들어가는 값이다).
    assert result.control_request_id
    assert result.command_id == str(command.id)
    assert result.status == "FAILED"
    # raw 예외 메시지(str(exc))가 아니라 고정 사용자 사유만 저장한다
    assert repo.failed_commands == [(str(command.id), "허브로 명령을 전송하지 못했습니다")]


@pytest.mark.asyncio
async def test_an_ack_that_arrives_first_is_not_overwritten_by_the_send_marking():
    """발행은 성공했는데 그 응답보다 허브 ACK 가 먼저 도착한 경우 — **SENT 로 되돌리지 않는다.**

    구 `mark_sent` 는 `WHERE id` 하나로 `status="SENT"` 를 썼다. 종착 방어가 없어
    `ACKED` 행을 `SENT` 로 되감았고, 저장 제약도 못 막았다
    (`ck_device_commands_acked_at` 은 `status != 'ACKED'` 면 무조건 통과라 `acked_at` 이
    남은 `SENT` 행이 DB 오류 없이 만들어졌다).

    이 경쟁은 형제 슬롯 `update_device_command_ack` 이 주석으로 적어 둔 바로 그것이다 —
    거기서는 "전송 마킹 전에 ACK 가 먼저 도착할 수 있다"를 근거로 분기를 두었는데,
    반대쪽인 전송 마킹에는 아무 방어가 없었다.
    """

    class AckArrivesBeforeTheSendIsRecorded(FakeCommandService):
        def __init__(self, repo):
            super().__init__()
            self.repo = repo

        async def send_command(self, hub_id: str, commands: list) -> None:
            await super().send_command(hub_id, commands)
            # 발행은 됐고, 그 직후 ACK 가 도착했다.
            for command in self.repo.issued.values():
                command.mark_sent(now=command.created_at, mqtt_cmd_id=self.next_cmd_id)
                command.mark_acked(now=command.created_at)

    repo = FakeDashboardManualControlRepository(
        reachable_target()
    )
    usecase = ManualControlUsecase(repo, repo, AckArrivesBeforeTheSendIsRecorded(repo))
    admin = DashboardSession(member_id=str(MEMBER_ID), email="admin@example.com", is_platform_admin=True)
    request = command_args(power="OFF")

    result = await usecase.execute(store_id=str(STORE_ID), admin=admin, **request)

    (command,) = repo.created_records[0]
    # 도착 사실이 지워지지 않았다.
    assert command.status is CommandStatus.ACKED
    assert command.acked_at is not None
    # 응답은 전과 같다 — 발행 자체는 성공했다.
    assert result.status == "PENDING"


@pytest.mark.asyncio
async def test_publish_failure_does_not_overturn_a_command_that_already_arrived():
    """발행이 예외로 끝났는데 그 사이 ACK 가 도착했으면 **FAILED 로 덮지 않는다.**

    구 `mark_failed` 는 `WHERE id` 하나로 상태를 썼다 — 종착 방어가 없어 `ACKED` 행을
    `FAILED` 로 되돌렸고, 저장 제약도 못 막았다(`ck_device_commands_acked_at` 은
    `status != 'ACKED'` 면 무조건 통과라 `acked_at` 이 남은 `FAILED` 행이 생겼다).
    도달 경로는 형제 슬롯 `update_device_command_ack` 이 주석으로 적어 둔 그 경쟁의
    반대 방향이다(발행 → publish → 마킹 사이에 ACK 가 먼저 도착).

    지금은 정본 U 가 잠근 행을 엔티티로 복원해 `DeviceCommand.fail` 에 물어보므로
    그 덮어쓰기가 없다.
    """

    class AckArrivesDuringPublish(FakeCommandService):
        """publish 가 터지기 **전에** 그 명령이 ACK 되는 경쟁을 재현한다."""

        def __init__(self, repo):
            super().__init__(should_fail=True)
            self.repo = repo

        async def send_command(self, hub_id: str, commands: list) -> None:
            for command in self.repo.issued.values():
                command.mark_acked(now=command.created_at)
            raise RuntimeError("mqtt publish failed")

    repo = FakeDashboardManualControlRepository(
        reachable_target()
    )
    usecase = ManualControlUsecase(repo, repo, AckArrivesDuringPublish(repo))
    admin = DashboardSession(member_id=str(MEMBER_ID), email="admin@example.com", is_platform_admin=True)
    request = command_args(power="OFF")

    result = await usecase.execute(store_id=str(STORE_ID), admin=admin, **request)

    (command,) = repo.created_records[0]
    # 도착한 명령이 실패로 뒤집히지 않았다.
    assert command.status is CommandStatus.ACKED
    assert command.error_message is None
    # 화면에는 FAILED 라고 거짓말하지 않는다.
    assert result.status == "PENDING"


@pytest.mark.asyncio
async def test_manual_control_failure_reason_hides_raw_exception_but_logs_it(caplog):
    """raw 예외 메시지는 SQL 조각·내부 구현이 섞일 수 있으므로 DB(=FE 노출 경로)에
    저장하지 않는다. 대신 서버 로그에는 logger.exception으로 raw가 남아야 한다."""

    class SqlLeakCommandService(FakeCommandService):
        async def send_command(self, hub_id: str, commands: list) -> None:
            raise RuntimeError("insert into device_commands values ('leak')")

    repo = FakeDashboardManualControlRepository(
        reachable_target()
    )
    usecase = ManualControlUsecase(repo, repo, SqlLeakCommandService())
    admin = DashboardSession(member_id=str(MEMBER_ID), email="admin@example.com", is_platform_admin=True)
    request = command_args(power="OFF")

    import logging

    with caplog.at_level(logging.ERROR):
        result = await usecase.execute(store_id=str(STORE_ID), admin=admin, **request)

    assert result.status == "FAILED"
    _, stored_reason = repo.failed_commands[0]
    assert stored_reason == "허브로 명령을 전송하지 못했습니다"
    assert "insert into" not in stored_reason
    # raw 예외는 서버 로그에만 남는다 (exc_info 포함)
    assert "insert into device_commands values ('leak')" in caplog.text


@pytest.mark.asyncio
async def test_manual_control_rejects_invalid_payload_with_dashboard_400_error():
    repo = FakeDashboardManualControlRepository(
        reachable_target()
    )
    usecase = ManualControlUsecase(repo, repo, FakeCommandService())
    admin = DashboardSession(member_id=str(MEMBER_ID), email="admin@example.com", is_platform_admin=True)
    request = command_args(power="INVALID")

    from app.common.error import AppException, DeviceErrorCode

    with pytest.raises(AppException) as exc_info:
        await usecase.execute(store_id=str(STORE_ID), admin=admin, **request)

    assert exc_info.value.error_code == DeviceErrorCode.DASHBOARD_INVALID_CONTROL_PAYLOAD


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "control_request",
    [
        command_args(power="ON", fan="TURBO"),
        command_args(power="ON", swing="DIAGONAL"),
    ],
)
async def test_manual_control_rejects_invalid_fan_or_swing_values(control_request):
    repo = FakeDashboardManualControlRepository(
        reachable_target()
    )
    usecase = ManualControlUsecase(repo, repo, FakeCommandService())
    admin = DashboardSession(member_id=str(MEMBER_ID), email="admin@example.com", is_platform_admin=True)

    from app.common.error import AppException, DeviceErrorCode

    with pytest.raises(AppException) as exc_info:
        await usecase.execute(store_id=str(STORE_ID), admin=admin, **control_request)

    assert exc_info.value.error_code == DeviceErrorCode.DASHBOARD_INVALID_CONTROL_PAYLOAD


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("target_temp_c", "왜"),
    [
        (MIN_SAFE_TARGET_TEMP_C - 0.1, "안전 하한 바로 아래"),
        (MAX_SAFE_TARGET_TEMP_C + 0.1, "안전 상한 바로 위"),
        (35, "전에는 통과한 뒤 30 으로 조용히 바뀌던 값"),
        (0, "옛 경계(0<t<40)가 막던 자리 — 지금도 막는다"),
    ],
)
async def test_temperature_outside_the_safe_range_is_refused_not_adjusted(target_temp_c, 왜):
    """범위 밖 온도는 **거절한다.** {왜}

    ⚠️ 펌웨어는 16~30 만 받아 그 밖은 `Command` 가 조용히 clamp 한다. 전에는 이 경계가
    `0 < temp < 40` 이라 35도 요청이 통과한 뒤 30도로 바뀌어 나갔다 — 요청한 값과 나간 값이
    다른데 화면은 성공이라고 답했다. 2026-08-03 뮤테이션 실측: 경계를 되돌려도 전 스위트가
    초록이었다(가드에 그물이 없었다).
    """
    repo = FakeDashboardManualControlRepository(
        reachable_target()
    )
    usecase = ManualControlUsecase(repo, repo, FakeCommandService())
    admin = DashboardSession(member_id=str(MEMBER_ID), email="admin@example.com", is_platform_admin=True)

    with pytest.raises(AppException) as exc_info:
        await usecase.execute(
            store_id=str(STORE_ID), admin=admin, **command_args(power="ON", target_temp_c=target_temp_c)
        )

    assert exc_info.value.error_code == DeviceErrorCode.DASHBOARD_INVALID_CONTROL_PAYLOAD
    # 거절은 발행 전이다 — 레코드도 안 남는다.
    assert repo.created_records == []


@pytest.mark.asyncio
@pytest.mark.parametrize("target_temp_c", [MIN_SAFE_TARGET_TEMP_C, MAX_SAFE_TARGET_TEMP_C, 24])
async def test_temperature_on_the_safe_boundary_is_accepted(target_temp_c):
    """경계값은 통과한다 — 16·30 은 펌웨어가 받는 값이라 거절할 이유가 없다."""
    repo = FakeDashboardManualControlRepository(
        reachable_target()
    )
    usecase = ManualControlUsecase(repo, repo, FakeCommandService(), clock=lambda: ISSUED_AT)
    admin = DashboardSession(member_id=str(MEMBER_ID), email="admin@example.com", is_platform_admin=True)

    result = await usecase.execute(
        store_id=str(STORE_ID), admin=admin, **command_args(power="ON", target_temp_c=target_temp_c)
    )

    assert result.status == "PENDING"
    assert repo.payload_at_issue["temp"] == int(target_temp_c)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("target", "왜"),
    [
        (None, "그런 에어컨이 없거나 남의 매장 것이다"),
        (reachable_target(aircon_status="INACTIVE"), "철거·교체된 에어컨"),
        (
            reachable_target(ir_node_id=None, ir_node_status=None, ir_node_mac=None, hub_id=None, hub_status=None, hub_mac=None),
            "IR 노드가 아직 안 붙었다 — 2026-08-03 실측: 본죽&비빔밥 두 대가 이 상태",
        ),
        (reachable_target(ir_node_status="OFFLINE"), "노드가 응답을 끊었다"),
        (reachable_target(hub_status="OFFLINE"), "허브가 죽어 명령이 나갈 길이 없다"),
    ],
)
async def test_an_unreachable_target_is_refused_before_anything_is_written(target, 왜):
    """보낼 수 없으면 **레코드도 발행도 시작하지 않는다.** {왜}

    ⚠️ 조회는 매장 경계만 걸고 상태를 값으로 실어 온다(2026-08-04). 그래서 이 판정이
    유즈케이스에 있고, 지우면 못 쏘는 대상에 명령을 만들어 발행까지 간다.
    """
    repo = FakeDashboardManualControlRepository(target)
    command_service = FakeCommandService()
    usecase = ManualControlUsecase(repo, repo, command_service, clock=lambda: ISSUED_AT)
    admin = DashboardSession(member_id=str(MEMBER_ID), email="admin@example.com", is_platform_admin=True)

    with pytest.raises(AppException) as exc_info:
        await usecase.execute(store_id=str(STORE_ID), admin=admin, **command_args(power="ON"))

    assert exc_info.value.error_code == DeviceErrorCode.DASHBOARD_AIRCON_NOT_FOUND
    assert repo.created_records == []
    assert command_service.envelopes == []


@pytest.mark.asyncio
async def test_a_provisioning_device_can_still_receive_commands():
    """갓 붙은 기기(`PROVISIONING`)에도 보낸다 — 첫 수신 전까지 그 상태에 머무는데
    그 사이에도 IR 은 나간다. 여기서 막으면 설치 직후 제어가 안 된다."""
    repo = FakeDashboardManualControlRepository(
        reachable_target(ir_node_status="PROVISIONING", hub_status="PROVISIONING")
    )
    usecase = ManualControlUsecase(repo, repo, FakeCommandService(), clock=lambda: ISSUED_AT)
    admin = DashboardSession(member_id=str(MEMBER_ID), email="admin@example.com", is_platform_admin=True)

    result = await usecase.execute(store_id=str(STORE_ID), admin=admin, **command_args(power="ON"))

    assert result.status == "PENDING"
