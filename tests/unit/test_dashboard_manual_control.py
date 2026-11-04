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
from app.core.ports.contracts.control import ManualControlTargetView
from app.core.ports.contracts.control_job import ManualControlJob
from app.core.domain.services.device.command_dispatch_service import CommandDispatchService
from app.core.domain.services.device.command_number_service import CommandNumberService
from app.core.ports.external.cache_keys import command_number_key
from tests.conftest import FakeJobQueue, make_command_number_service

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
        "hub_mac": "AA:BB:CC:DD:EE:00",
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
    """같은 가짜가 정본 포트(레코드 생성)와 조회 포트(대상 조회)를 함께 만족한다 —
    유스케이스에 같은 객체를 queries 자리와 기록 자리(`CommandDispatchService`) 둘에 넣는다."""

    def __init__(self, target: ManualControlTargetView | None):
        self.target = target
        self.created_records = []

    def get_manual_control_target(
        self,
        store_id: str,
        aircon_id: str,
    ) -> ManualControlTargetView | None:
        return self.target

    def create(self, command: DeviceCommand) -> DeviceCommand:
        # 실 저장소는 명령 id 를 만들지 않고 엔티티 것을 그대로 쓴다 — 가짜도 그렇게 한다.
        # control_request_id 만 저장 없이 발급된다(어느 테이블에도 없다).
        self.created_records.append((command,))
        return command


def manual_control(
    repo: FakeDashboardManualControlRepository,
    *,
    job_queue: FakeJobQueue | None = None,
    counter: CommandNumberService | None = None,
    clock=lambda: ISSUED_AT,
) -> ManualControlUsecase:
    """앱과 같은 조립이다. 기록과 큐 넣기는 진짜 `CommandDispatchService` 가 한다."""
    return ManualControlUsecase(
        repo,
        counter or make_command_number_service(),
        CommandDispatchService(device_command_repository=repo, job_queue=job_queue or FakeJobQueue()),
        clock=clock,
    )


ADMIN = DashboardSession(member_id=str(MEMBER_ID), email="admin@example.com", is_platform_admin=True)


@pytest.mark.asyncio
async def test_manual_control_records_a_numbered_pending_command_and_hands_it_to_the_control_worker():
    repo = FakeDashboardManualControlRepository(reachable_target())
    job_queue = FakeJobQueue()
    usecase = manual_control(repo, job_queue=job_queue)
    request = command_args(
        power="ON",
        mode="COOL",
        target_temp_c=24,
        fan="AUTO",
        swing="OFF",
    )

    result = await usecase.execute(store_id=str(STORE_ID), admin=ADMIN, **request)

    # 상관관계 id 는 usecase 가 만든다 — 어느 테이블에도 안 들어가는 값이라 「발급됐다」만 잰다.
    assert result.control_request_id
    # 응답은 접수증이다. 나갔는지는 제어 워커가 정하고 매장 명령 로그로 본다.
    assert result.status == "PENDING"
    (command,) = repo.created_records[0]
    assert len(repo.created_records) == 1
    assert command.aircon_id == AIRCON_ID
    assert command.node_id == IR_NODE_ID
    assert command.hub_id == HUB_ID
    assert command.member_id == MEMBER_ID
    assert command.store_id == STORE_ID
    assert command.command_type is CommandType.IR_SEND
    assert command.source is CommandSource.MANUAL
    # 기록할 때 번호가 정해진다. 그 허브의 첫 명령이라 1 이다.
    assert command.cmd_id == 1
    # 기록만 했고 아직 안 나갔다 — 저장 제약 ck_device_commands_sent_at.
    assert command.status is CommandStatus.PENDING
    assert command.sent_at is None
    # `expires_at` 은 저장소가 DB 시계로 찍는다(clock 규약 §6) — 그래서 `ttl` 을 안 준다.
    assert command.expires_at is None
    assert command.created_at == ISSUED_AT
    # TG-140: payload는 펌웨어 계약대로 bool/uint (문자열 아님).
    # power ON→True, mode COOL→1, fan AUTO→0, swing OFF→False.
    # `mqtt_cmd_id` 키는 옛 코드로 되돌렸을 때 ACK 가 행을 찾게 남기는 사본이다. 허브로는 안 나간다.
    assert command.payload == {
        "power": True,
        "mode": 1,
        "temp": 24,
        "fan": 0,
        "swing": False,
        "mqtt_cmd_id": 1,
    }
    # 응답의 command_id 는 엔티티가 발급한 식별자다 — 저장소가 따로 만들지 않는다.
    assert result.command_id == str(command.id)
    # 제어 워커에게는 행의 id 만 넘긴다. 무엇을 보낼지는 워커가 행을 읽어 정한다.
    assert job_queue.jobs == [ManualControlJob(command_id=command.id)]


@pytest.mark.asyncio
async def test_manual_control_numbers_per_hub_mac():
    """번호는 허브 MAC 마다 따로다 — 허브는 자기 번호로 옛 명령을 거른다. UUID 로 세면 허브와 안 맞는다."""
    repo = FakeDashboardManualControlRepository(reachable_target(hub_mac="AA:BB:CC:DD:EE:01"))
    counter = make_command_number_service()
    usecase = manual_control(repo, counter=counter)

    await usecase.execute(store_id=str(STORE_ID), admin=ADMIN, **command_args(power="ON"))
    await usecase.execute(store_id=str(STORE_ID), admin=ADMIN, **command_args(power="OFF"))

    assert [record[0].cmd_id for record in repo.created_records] == [1, 2]
    assert counter.cache.values == {command_number_key("AA:BB:CC:DD:EE:01"): 2}


@pytest.mark.asyncio
async def test_manual_control_still_answers_pending_when_the_queue_is_down():
    """큐에 못 넣어도 기록은 남고 응답은 접수됨이다. 안 나간 명령은 와치독이 다시 넣는다."""
    repo = FakeDashboardManualControlRepository(reachable_target())
    usecase = manual_control(repo, job_queue=FakeJobQueue(fail=True))

    result = await usecase.execute(store_id=str(STORE_ID), admin=ADMIN, **command_args(power="OFF"))

    (command,) = repo.created_records[0]
    assert result.status == "PENDING"
    assert result.command_id == str(command.id)
    assert command.status is CommandStatus.PENDING


@pytest.mark.asyncio
async def test_manual_control_rejects_invalid_payload_with_dashboard_400_error():
    repo = FakeDashboardManualControlRepository(reachable_target())
    usecase = manual_control(repo)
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
    repo = FakeDashboardManualControlRepository(reachable_target())
    usecase = manual_control(repo)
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

    NOTE 펌웨어는 16~30 만 받아 그 밖은 `Command` 가 조용히 clamp 한다. 전에는 이 경계가
    `0 < temp < 40` 이라 35도 요청이 통과한 뒤 30도로 바뀌어 나갔다 — 요청한 값과 나간 값이
    다른데 화면은 성공이라고 답했다. 2026-08-03 뮤테이션 실측: 경계를 되돌려도 전 스위트가
    초록이었다(가드에 그물이 없었다).
    """
    repo = FakeDashboardManualControlRepository(reachable_target())
    usecase = manual_control(repo)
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
    repo = FakeDashboardManualControlRepository(reachable_target())
    usecase = manual_control(repo)
    admin = DashboardSession(member_id=str(MEMBER_ID), email="admin@example.com", is_platform_admin=True)

    result = await usecase.execute(
        store_id=str(STORE_ID), admin=admin, **command_args(power="ON", target_temp_c=target_temp_c)
    )

    assert result.status == "PENDING"
    assert repo.created_records[0][0].payload["temp"] == int(target_temp_c)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("target", "왜"),
    [
        (None, "그런 에어컨이 없거나 남의 매장 것이다"),
        (reachable_target(aircon_status="INACTIVE"), "철거·교체된 에어컨"),
        (
            reachable_target(
                ir_node_id=None,
                ir_node_status=None,
                ir_node_mac=None,
                hub_id=None,
                hub_status=None,
                hub_mac=None,
            ),
            "IR 노드가 아직 안 붙었다 — 2026-08-03 실측: 본죽&비빔밥 두 대가 이 상태",
        ),
        (reachable_target(ir_node_status="OFFLINE"), "노드가 응답을 끊었다"),
        (reachable_target(hub_status="OFFLINE"), "허브가 죽어 명령이 나갈 길이 없다"),
    ],
)
async def test_an_unreachable_target_is_refused_before_anything_is_written(target, 왜):
    """보낼 수 없으면 **레코드도 발행도 시작하지 않는다.** {왜}

    NOTE 조회는 매장 경계만 걸고 상태를 값으로 실어 온다(2026-08-04). 그래서 이 판정이
    유즈케이스에 있고, 지우면 못 쏘는 대상에 명령을 만들어 발행까지 간다.
    """
    repo = FakeDashboardManualControlRepository(target)
    job_queue = FakeJobQueue()
    usecase = manual_control(repo, job_queue=job_queue)
    admin = DashboardSession(member_id=str(MEMBER_ID), email="admin@example.com", is_platform_admin=True)

    with pytest.raises(AppException) as exc_info:
        await usecase.execute(store_id=str(STORE_ID), admin=admin, **command_args(power="ON"))

    assert exc_info.value.error_code == DeviceErrorCode.DASHBOARD_AIRCON_NOT_FOUND
    assert repo.created_records == []
    assert job_queue.jobs == []


@pytest.mark.asyncio
async def test_a_provisioning_device_can_still_receive_commands():
    """갓 붙은 기기(`PROVISIONING`)에도 보낸다 — 첫 수신 전까지 그 상태에 머무는데
    그 사이에도 IR 은 나간다. 여기서 막으면 설치 직후 제어가 안 된다."""
    repo = FakeDashboardManualControlRepository(
        reachable_target(ir_node_status="PROVISIONING", hub_status="PROVISIONING")
    )
    usecase = manual_control(repo)
    admin = DashboardSession(member_id=str(MEMBER_ID), email="admin@example.com", is_platform_admin=True)

    result = await usecase.execute(store_id=str(STORE_ID), admin=admin, **command_args(power="ON"))

    assert result.status == "PENDING"
