import asyncio
import json
import logging
import threading
from datetime import datetime, timezone

from app.core.ports.models import Command, CommandEnvelope
from app.core.domain.models import CommandLog
from app.core.ports.repository import SensorRepository
from app.core.ports.message_broker import CommandPublisher

logger = logging.getLogger(__name__)


class CommandService:
    """디바이스 명령 도메인 서비스. cmd_id 채번, DB 저장, MQTT 발행을 원자적으로 처리한다."""

    def __init__(self, repo: SensorRepository, publisher: CommandPublisher):
        self.repo = repo
        self.publisher = publisher
        self._cmd_id_counter: int | None = None  # lazy — 첫 채번 때 DB max에서 이어간다
        self._cmd_id_lock = threading.Lock()

    def _next_cmd_id(self) -> int:
        """1~65535 순환 채번 (thread-safe).

        메모리 전용 카운터는 재시작 시 1부터 다시 시작해 runtime.command_logs의
        pending 부분 UNIQUE (hub_id, cmd_id)와 충돌한다 → DB max에서 이어간다.
        """
        with self._cmd_id_lock:
            if self._cmd_id_counter is None:
                try:
                    self._cmd_id_counter = int(self.repo.get_max_cmd_id() or 0)
                except Exception:
                    logger.error("cmd_id seed 실패 — 0으로 폴백", extra={"_obs": {
                        "event": "cmd_id_seed_failed", "log_group": "system",
                        "payload": {"counter_source": "db_max_cmd_id"},
                    }})
                    self._cmd_id_counter = 0
            self._cmd_id_counter = (self._cmd_id_counter % 65535) + 1
            return self._cmd_id_counter

    async def send_command(self, hub_id: str, commands: list[Command]):
        """명령을 허브에 전송한다. cmd_id 채번 → CommandLog DB 저장 → MQTT 발행."""
        for cmd in commands:
            if cmd.cmd_id == 0:
                cmd.cmd_id = self._next_cmd_id()

        now = datetime.now(timezone.utc).isoformat()
        logs = [
            CommandLog(
                cmd_id=cmd.cmd_id, hub_id=hub_id, target=cmd.target,
                type=cmd.type, payload=json.dumps(cmd.payload),
                created_at=now,
            )
            for cmd in commands
        ]
        await asyncio.to_thread(self._save_command_logs, logs)
        envelope = CommandEnvelope(hub_id=hub_id, commands=commands)
        await self.publisher.publish_commands(envelope)

    def _save_command_logs(self, logs: list[CommandLog]) -> None:
        for log in logs:
            self.repo.save_command_log(log)

    def process_ack(self, hub_id: str, cmd_id: int, success: bool):
        """MQTT ACK 수신 시 명령 상태를 업데이트한다 (pending → success/fail)."""
        self.repo.update_command_ack(hub_id, cmd_id, success)
        self.repo.update_device_command_ack(hub_id, cmd_id, success)

    def get_command_logs(self, hub_id: str, limit: int = 50):
        """허브의 명령 이력을 조회한다."""
        return self.repo.get_command_logs(hub_id, limit)
