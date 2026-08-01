"""CommandService cmd_id 채번 + 허브 식별자 해석 테스트.

cmd_id 카운터가 메모리 전용이면 서버 재시작 시 1부터 다시 채번되어
runtime.command_logs의 pending 부분 UNIQUE (hub_id, cmd_id)와 충돌한다
(실측: 재시작 후 첫 수동 제어가 UniqueViolation으로 FAILED).
재시작 시 DB의 마지막 cmd_id 다음부터 이어가야 한다.

허브는 자기 MAC 토픽만 구독하므로 발행 대상은 항상 MAC이어야 한다. 이 해석을
호출자 규율에 맡기면 빠뜨렸을 때 예외 없이 명령이 유실된다(F3 버그, 2242fd0).
그래서 send_command가 해석을 직접 소유한다.
"""

from datetime import datetime, timezone

import pytest

from app.core.domain.services.device.command_service import CommandService
from app.core.ports.contracts.command import Command

_HUB_UUID = "11111111-2222-3333-4444-555555555555"
_HUB_MAC = "AA:BB:CC:DD:EE:01"


class FakeRepo:
    def __init__(self, max_cmd_id: int = 0):
        self.max_cmd_id = max_cmd_id
        self.saved = []
        self.settled = []
        self.device_acks = []

    def get_max_cmd_id(self) -> int:
        return self.max_cmd_id

    def issue(self, log):
        self.saved.append(log)

    def settle(self, *, hub_id, cmd_id, outcome, now):
        # 원자 `settle` — 서비스가 bool 을 어휘로 번역해 내리는지, 시각을 함께
        # 내리는지가 여기서 보인다. 0행 무음이라 반환은 rowcount 다.
        self.settled.append({"hub_id": hub_id, "cmd_id": cmd_id, "outcome": outcome, "now": now})
        return 1

    # device_commands 쪽은 이 판의 범위 밖이라 bool 계약 그대로다.
    def update_device_command_ack(self, hub_id, cmd_id, success):
        self.device_acks.append((hub_id, cmd_id, success))


class FakePublisher:
    def __init__(self):
        self.envelopes = []

    async def publish_commands(self, envelope):
        self.envelopes.append(envelope)


class FakeHubService:
    """UUID 하나만 아는 최소 해석기 — UUID면 MAC으로, 아니면 그대로 반환."""

    def __init__(self, mapping: dict[str, str] | None = None):
        self.mapping = mapping if mapping is not None else {_HUB_UUID: _HUB_MAC}

    def resolve_mac(self, hub_id: str) -> str:
        return self.mapping.get(hub_id, hub_id)


@pytest.mark.asyncio
async def test_cmd_id_resumes_from_db_max_after_restart():
    """재시작(새 인스턴스)이어도 DB max 다음 번호부터 채번한다."""
    repo = FakeRepo(max_cmd_id=41)
    service = CommandService(
        repo=repo, telemetry_repo=repo, publisher=FakePublisher(), hub_service=FakeHubService()
    )

    cmd = Command(target="AA:BB:CC:DD:EE:12", type="IR_SEND", payload={"power": "ON"})
    await service.send_command("AA:BB:CC:DD:EE:01", [cmd])

    assert cmd.cmd_id == 42


@pytest.mark.asyncio
async def test_cmd_id_starts_from_one_on_empty_db():
    repo = FakeRepo(max_cmd_id=0)
    service = CommandService(
        repo=repo, telemetry_repo=repo, publisher=FakePublisher(), hub_service=FakeHubService()
    )

    cmd = Command(target="AA:BB:CC:DD:EE:12", type="IR_SEND", payload={})
    await service.send_command("AA:BB:CC:DD:EE:01", [cmd])

    assert cmd.cmd_id == 1


@pytest.mark.asyncio
async def test_send_command_resolves_uuid_to_mac_before_publishing():
    """UUID를 넘겨도 MAC 토픽으로 발행된다 — 해석을 호출자에게 맡기지 않는다.

    허브는 자기 MAC 토픽만 구독하므로 UUID로 발행하면 예외 없이 명령이 유실된다.
    호출자가 resolve를 잊는 실수(F3)를 구조적으로 불가능하게 만드는 계약이다.
    """
    repo = FakeRepo()
    publisher = FakePublisher()
    service = CommandService(
        repo=repo, telemetry_repo=repo, publisher=publisher, hub_service=FakeHubService()
    )

    cmd = Command(target="AA:BB:CC:DD:EE:12", type="TEST", payload={})
    await service.send_command(_HUB_UUID, [cmd])

    # 발행 토픽 기준값
    assert publisher.envelopes[0].hub_id == _HUB_MAC
    # 명령 로그도 해석된 MAC으로 남아야 조회·ACK가 같은 키를 쓴다
    assert repo.saved[0].hub_id == _HUB_MAC


@pytest.mark.asyncio
async def test_send_command_passes_mac_through_unchanged():
    """이미 MAC이면 그대로 발행한다(기존 호출자 동작 보존)."""
    repo = FakeRepo()
    publisher = FakePublisher()
    service = CommandService(
        repo=repo, telemetry_repo=repo, publisher=publisher, hub_service=FakeHubService()
    )

    cmd = Command(target="AA:BB:CC:DD:EE:12", type="TEST", payload={})
    await service.send_command(_HUB_MAC, [cmd])

    assert publisher.envelopes[0].hub_id == _HUB_MAC


@pytest.mark.parametrize(("success", "outcome"), [(True, "success"), (False, "fail")])
def test_process_ack_translates_the_bool_into_the_settle_vocabulary(success, outcome):
    """bool 플래그는 서비스 경계에서 끝난다 — 저장소 포트에는 `outcome=` 어휘로 내린다.

    MQTT 구독자가 넘기는 와이어 모양(`on_ack(hub_id, cmd_id, success)`)은 그대로 두되,
    두 업무 전이를 bool 로 가르던 것을 원자 `settle` 의 어휘로 바꾼 것이 배치표 §8 이다.
    `device_commands` 쪽(항목 8, 미해결①)은 아직 bool 이라 그 비대칭도 함께 잰다 —
    "둘 다 옮겼다"로 읽히면 안 된다.
    """
    repo = FakeRepo()
    service = CommandService(
        repo=repo, telemetry_repo=repo, publisher=FakePublisher(), hub_service=FakeHubService()
    )

    service.process_ack(_HUB_MAC, 42, success)

    assert [(s["hub_id"], s["cmd_id"], s["outcome"]) for s in repo.settled] == [(_HUB_MAC, 42, outcome)]
    assert repo.device_acks == [(_HUB_MAC, 42, success)]


def test_process_ack_supplies_the_ack_time_from_the_app_clock():
    """`acked_at` 은 DB 시계가 아니라 서비스가 읽어 내리는 앱 시계다(clock 규약 §3).

    전에는 어댑터가 `func.now()` 로 직접 찍었다. 어댑터·포트는 시계를 주입받지 않으므로
    그 값이 문장 밖에서 와야 하고, 이 경로는 MQTT 콜백이라 usecase 주입점이 없다.
    ⚠️ 이 테스트는 "시각이 실려 온다"까지만 잰다 — 그 값이 DB 에 그대로 찍히는지는
    실 DB 쪽(`test_seam_repositories_db` 의 command_logs 그물)이 잰다.
    """
    repo = FakeRepo()
    service = CommandService(
        repo=repo, telemetry_repo=repo, publisher=FakePublisher(), hub_service=FakeHubService()
    )
    before = datetime.now(timezone.utc)

    service.process_ack(_HUB_MAC, 7, True)

    after = datetime.now(timezone.utc)
    now = repo.settled[0]["now"]
    assert now.tzinfo is not None, "naive datetime 을 내리면 저장 시각이 서버 로컬시간 가정에 흔들린다"
    assert before <= now <= after
