"""CommandService cmd_id 채번 테스트.

cmd_id 카운터가 메모리 전용이면 서버 재시작 시 1부터 다시 채번되어
runtime.command_logs의 pending 부분 UNIQUE (hub_id, cmd_id)와 충돌한다
(실측: 재시작 후 첫 수동 제어가 UniqueViolation으로 FAILED).
재시작 시 DB의 마지막 cmd_id 다음부터 이어가야 한다.
"""

import pytest

from app.core.domain.services.device.command_service import CommandService
from app.core.ports.models import Command


class FakeRepo:
    def __init__(self, max_cmd_id: int = 0):
        self.max_cmd_id = max_cmd_id
        self.saved = []

    def get_max_cmd_id(self) -> int:
        return self.max_cmd_id

    def save_command_log(self, log):
        self.saved.append(log)


class FakePublisher:
    def __init__(self):
        self.envelopes = []

    async def publish_commands(self, envelope):
        self.envelopes.append(envelope)


@pytest.mark.asyncio
async def test_cmd_id_resumes_from_db_max_after_restart():
    """재시작(새 인스턴스)이어도 DB max 다음 번호부터 채번한다."""
    repo = FakeRepo(max_cmd_id=41)
    service = CommandService(repo=repo, publisher=FakePublisher())

    cmd = Command(target="AA:BB:CC:DD:EE:12", type="IR_SEND", payload={"power": "ON"})
    await service.send_command("AA:BB:CC:DD:EE:01", [cmd])

    assert cmd.cmd_id == 42


@pytest.mark.asyncio
async def test_cmd_id_starts_from_one_on_empty_db():
    repo = FakeRepo(max_cmd_id=0)
    service = CommandService(repo=repo, publisher=FakePublisher())

    cmd = Command(target="AA:BB:CC:DD:EE:12", type="IR_SEND", payload={})
    await service.send_command("AA:BB:CC:DD:EE:01", [cmd])

    assert cmd.cmd_id == 1
