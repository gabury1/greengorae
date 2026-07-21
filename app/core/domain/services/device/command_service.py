"""디바이스 명령 전송 서비스.

핵심 책임:
- send_command: cmd_id 채번 → CommandLog 저장 → MQTT 발행을 한 흐름으로 조율.
- _next_cmd_id: 1~65535 순환 채번을 thread-safe하게 수행(재시작 후 DB max에서 이어감).
- process_ack / get_command_logs: ACK 반영·이력 조회를 포트로 위임.

주요 협력자:
- SensorRepository(포트): cmd_id seed, CommandLog 저장/조회, ACK 상태 갱신.
- CommandPublisher(포트): CommandEnvelope를 MQTT로 발행.
- Command·CommandEnvelope·CommandLog(domain.models): 주고받는 데이터 형태.
"""

import asyncio
import json
import logging
import threading
from datetime import datetime, timezone

from app.core.domain.models import Command, CommandEnvelope, CommandLog
from app.core.ports.repositories.repository import SensorRepository
from app.core.ports.external.message_broker import CommandPublisher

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
        # WHY lock: to_thread(_save_command_logs)로 워커 스레드가 섞여 돌 수 있어
        #   counter 증가가 원자적이어야 cmd_id 중복 채번을 막는다.
        with self._cmd_id_lock:
            if self._cmd_id_counter is None:
                try:
                    self._cmd_id_counter = int(self.repo.get_max_cmd_id() or 0)
                except Exception:
                    # seed 실패해도 0 폴백으로 서비스 지속 — 최악의 경우만 pending 충돌 가능.
                    logger.error(
                        "cmd_id seed 실패 — 0으로 폴백",
                        extra={
                            "_obs": {
                                "event": "cmd_id_seed_failed",
                                "log_group": "system",
                                "payload": {"counter_source": "db_max_cmd_id"},
                            }
                        },
                    )
                    self._cmd_id_counter = 0
            # 65535에서 %65535+1 → 1로 되돌아 0을 절대 내지 않음(0은 "미채번" 센티널).
            self._cmd_id_counter = (self._cmd_id_counter % 65535) + 1
            return self._cmd_id_counter

    async def send_command(self, hub_id: str, commands: list[Command]):
        """명령을 허브에 전송한다. cmd_id 채번 → CommandLog DB 저장 → MQTT 발행.

        FIXME(허브 식별자 계약): 파라미터 이름이 실제 계약과 다르다. 이름은 `hub_id`인데
          발행 토픽이 MAC 기준이라 실계약은 **MAC**이며, 정상 호출자는 전부 `hub_mac`을
          넘긴다(manual_control은 `target.hub_mac`, 나머지는 `HubService.resolve_mac()` 결과).
          이름도 타입(`str`)도 무엇을 넣어야 하는지 말해주지 않고, UUID를 넣어도 예외가
          나지 않고 허브가 구독하지 않는 토픽으로 발행돼 **조용히 유실**된다.
          이것이 F3 버그(hub_status·test가 UUID를 그대로 넘기던 문제, `2242fd0`)의 근본
          원인이며, `device_router`의 `/hubs/{hub_id}/command`에 아직 같은 형태가 남아 있다.
          고치는 방향: "호출 전에 resolve_mac을 잊지 말자"는 규율에 기대지 말고
          파라미터를 `hub_mac`으로 정명(더 가면 `HubMac` 값객체)해 계약을 강제한다.
          그러면 UUID를 넘기는 실수가 구조적으로 불가능해진다.
        """
        # cmd_id==0은 "아직 미채번" 센티널 — 호출자가 지정한 id는 그대로 존중한다.
        for cmd in commands:
            if cmd.cmd_id == 0:
                cmd.cmd_id = self._next_cmd_id()

        now = datetime.now(timezone.utc).isoformat()
        logs = [
            CommandLog(
                cmd_id=cmd.cmd_id,
                hub_id=hub_id,
                target=cmd.target,
                type=cmd.type,
                payload=json.dumps(cmd.payload),
                created_at=now,
            )
            for cmd in commands
        ]
        # 순서 보장: 발행 전에 로그를 먼저 남겨야 ACK가 참조할 pending 행이 존재한다.
        #   동기 DB 호출을 to_thread로 밀어 async 이벤트 루프를 막지 않는다.
        await asyncio.to_thread(self._save_command_logs, logs)
        envelope = CommandEnvelope(hub_id=hub_id, commands=commands)
        await self.publisher.publish_commands(envelope)

    def _save_command_logs(self, logs: list[CommandLog]) -> None:
        for log in logs:
            self.repo.save_command_log(log)

    def process_ack(self, hub_id: str, cmd_id: int, success: bool):
        """MQTT ACK 수신 시 명령 상태를 업데이트한다 (pending → success/fail)."""
        # 두 테이블(command_logs / device 상태) 모두 반영 — 이력과 현재상태를 함께 맞춘다.
        self.repo.update_command_ack(hub_id, cmd_id, success)
        self.repo.update_device_command_ack(hub_id, cmd_id, success)

    def get_command_logs(self, hub_id: str, limit: int = 50):
        """허브의 명령 이력을 조회한다."""
        return self.repo.get_command_logs(hub_id, limit)
