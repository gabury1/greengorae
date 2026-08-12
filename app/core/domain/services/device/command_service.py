"""domain · Service — 명령이 어느 번호·어느 허브로 나가고, ACK 가 무엇을 종착시키는가.

허브로 나가는 명령의 신원(cmd_id 채번 · 허브 식별자 해석)과 그 명령이 남기는 흔적(발행 전
로그 · ACK 정착)을 소유한다. cmd_id 는 허브 하나에 매인 값이 아니라 전 프로세스가 나눠 쓰는
순환 번호라 어느 한 엔티티의 상태로 답할 수 없고, ACK 한 건은 두 테이블(command_logs ·
device_commands)에 걸쳐 정착하므로 한 엔티티에 담기지 않는다.

- cmd_id 는 1~65535 순환이고 0 은 "미채번" 센티널이라 절대 내지 않는다.
- 로그 발급이 MQTT 발행보다 **먼저**다 — ACK 가 참조할 pending 행이 있어야 한다.
- ACK 의 성공/실패는 이 서비스 경계에서 어휘로 번역돼 내려간다(bool 은 밖으로 안 나간다).

주요 협력자
- `TelemetryRepository`(포트): cmd_id seed, CommandLog 발급(`issue`)·조회, ACK 정착(`settle`).
- `DeviceCommandRepository`(포트): device_commands 정본 R+U. command_logs 와 다른 테이블·
  다른 계약이라 따로 받는다 — cmd_id 채번은 telemetry 쪽이 진다.
- `CommandPublisher`(포트): CommandEnvelope 를 MQTT 로 발행.
- `HubService`(동레이어 서비스): 허브 식별자(UUID|MAC)를 발행용 MAC 으로 해석.
- `Command`·`CommandEnvelope`·`CommandLog`: 주고받는 데이터 형태.
"""

import asyncio
import json
import logging
import threading
from datetime import datetime, timezone

from app.common.error import AppException, DeviceErrorCode
from app.core.ports.contracts.command import Command, CommandEnvelope
from app.core.domain.models.record import CommandLog
from app.core.ports.repositories.device_command_repository import DeviceCommandRepository
from app.core.ports.repositories.telemetry_repository import TelemetryRepository
from app.core.ports.external.message_broker import CommandPublisher
from app.core.domain.services.device.hub_service import HubService

logger = logging.getLogger(__name__)

# ACK 가 실패를 알렸을 때 남기는 고정 사유. 브로커/장치가 준 원문을 그대로 싣지 않는다 —
# 이 값은 운영자 화면까지 나가므로 내부 문자열이 새면 안 된다.
_ACK_FAILURE_REASON = "MQTT ACK reported failure"


class CommandService:
    """디바이스 명령 도메인 서비스. cmd_id 채번, 로그 발급, MQTT 발행, ACK 정착을 진다."""

    def __init__(
        self,
        device_command_repository: DeviceCommandRepository,
        telemetry_repository: TelemetryRepository,
        publisher: CommandPublisher,
        hub_service: HubService,
    ):
        self.device_command_repository = device_command_repository
        self.telemetry_repository = telemetry_repository
        self.publisher = publisher
        self.hub_service = hub_service
        self._cmd_id_counter: int | None = None  # lazy — 첫 채번 때 DB max에서 이어간다
        self._cmd_id_lock = threading.Lock()

    def _next_cmd_id(self) -> int:
        """1~65535 순환 채번 (thread-safe).

        메모리 전용 카운터는 재시작 시 1부터 다시 시작해 runtime.command_logs의
        pending 부분 UNIQUE (hub_id, cmd_id)와 충돌한다 → DB max에서 이어간다.
        """
        # WHY lock: to_thread(_issue_command_logs)로 워커 스레드가 섞여 돌 수 있어
        #   counter 증가가 원자적이어야 cmd_id 중복 채번을 막는다.
        with self._cmd_id_lock:
            if self._cmd_id_counter is None:
                try:
                    self._cmd_id_counter = int(self.telemetry_repository.get_max_cmd_id() or 0)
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
        """명령을 허브에 전송한다. 식별자 해석 → cmd_id 채번 → CommandLog 저장 → MQTT 발행.

        `hub_id`는 UUID(내부 id)와 MAC 둘 다 받는다 — 어느 쪽이 오든 여기서 MAC으로
        해석한 뒤 발행한다. 허브는 자기 MAC 토픽만 구독하므로 해석을 빠뜨리면 예외 없이
        명령이 유실되는데(F3 버그, `2242fd0`), 그 해석을 호출자 규율에 맡기지 않고
        이 계약 안으로 들여와 실수 자체를 구조적으로 불가능하게 만든다.
        이미 MAC이면 해석은 no-op이라 기존 호출자 동작은 그대로다.
        """
        # 발행 토픽·명령 로그·ACK 조회가 전부 같은 키를 쓰도록, 해석을 맨 앞에서 한 번만 한다.
        hub_mac = self.hub_service.resolve_mac(hub_id)

        # cmd_id==0은 "아직 미채번" 센티널 — 호출자가 지정한 id는 그대로 존중한다.
        for cmd in commands:
            if cmd.cmd_id == 0:
                cmd.cmd_id = self._next_cmd_id()

        now = datetime.now(timezone.utc).isoformat()
        logs = [
            CommandLog(
                cmd_id=cmd.cmd_id,
                hub_id=hub_mac,
                target=cmd.target,
                type=cmd.type,
                payload=json.dumps(cmd.payload),
                created_at=now,
            )
            for cmd in commands
        ]
        # 순서 보장: 발행 전에 로그를 먼저 남겨야 ACK가 참조할 pending 행이 존재한다.
        #   동기 DB 호출을 to_thread로 밀어 async 이벤트 루프를 막지 않는다.
        await asyncio.to_thread(self._issue_command_logs, logs)
        envelope = CommandEnvelope(hub_id=hub_mac, commands=commands)
        await self.publisher.publish_commands(envelope)

    def _issue_command_logs(self, logs: list[CommandLog]) -> None:
        for log in logs:
            # 원자 `issue` — 죽은 pending 스윕 + INSERT 가 저 뒤에서 한 트랜잭션이다.
            self.telemetry_repository.issue(log)

    def process_ack(self, hub_id: str, cmd_id: int, success: bool):
        """MQTT ACK 수신 시 명령 상태를 업데이트한다 (pending → success/fail).

        `success: bool` 은 **이 서비스의 경계에서 끝난다.** MQTT 구독자가 넘기는 와이어
        모양이라 여기 계약은 그대로 두고(`container` 가 `subscriber.on_ack` 로 배선한다),
        저장소 포트에는 어휘(`CommandLogOutcome`)로 번역해 내린다 — bool 플래그가 두 업무
        전이를 가르던 것을 없애는 것이 원자 `settle` 의 취지다.
        `device_commands` 쪽은 정본 R+U 를 탄다 — bool 을 여기서 두 엔티티 행위
        (`mark_acked` / `fail`)로 갈라 내린다. 갈래도, 끝난 명령을 되돌리지 못하게 막는
        가드도 SQL 이 아니라 엔티티가 진다.
        """
        # 시각은 여기서 한 번 읽어 포트로 내린다 — 어댑터·포트는 시계를 주입받지 않는다
        # (clock 규약 §3). 이 경로는 MQTT 구독 콜백이라 usecase 를 안 거치므로 §2 의
        # "usecase 생성자 주입"을 쓸 자리가 없다 — 같은 파일의 `send_command` 가 이미
        # 같은 이유로 벽시계를 직접 읽는다(래칫 `_WALL_CLOCK_READS` 가 그 수를 동결한다).
        now = datetime.now(timezone.utc)
        # 두 테이블(command_logs / device 상태) 모두 반영 — 이력과 현재상태를 함께 맞춘다.
        self.telemetry_repository.settle(
            hub_id=hub_id,
            cmd_id=cmd_id,
            outcome="success" if success else "fail",
            now=now,
        )
        # 정본 R → U. ACK 는 우리 uuid 를 모르고 브로커 번호만 들고 오므로 먼저 되찾는다.
        # NOTE 조회와 갱신이 **두 트랜잭션**이다. 그 사이에 명령이 종착해도 U 의 `FOR UPDATE`
        #      와 엔티티 가드가 다시 판정하므로 잘못된 쓰기는 없다 — 한 트랜잭션으로 묶으려면
        #      `UnitOfWork` 를 이 서비스에 주입하면 된다(`app/core/ports/unit_of_work.py`).
        command = self.device_command_repository.find_latest(hub_mac=hub_id, mqtt_cmd_id=cmd_id)
        if command is None:
            # 로그로만 끝낸다 — MQTT 콜백이라 예외를 올려도 받을 곳이 없다.
            logger.warning("ack for an unknown command: hub=%s cmd_id=%s", hub_id, cmd_id)
            return
        try:
            self.device_command_repository.update(
                command.id,
                lambda acked: (
                    acked.mark_acked(now=now) if success else acked.fail(_ACK_FAILURE_REASON, now=now)
                ),
            )
        except AppException as transition:
            if transition.error_code is not DeviceErrorCode.COMMAND_TRANSITION_FORBIDDEN:
                raise
            # 이미 끝난 명령에 ACK 가 또 왔다(재전송·중복 배달). 엔티티가 거절하고
            # 여기 로그로 남는다 — 술어로 걸러 0행으로 삼키면 아무도 모른다.
            logger.warning(
                "ack arrived for a command that had already settled: hub=%s cmd_id=%s status=%s",
                hub_id,
                cmd_id,
                command.status.value,
            )

    def get_command_logs(self, hub_id: str, limit: int = 50):
        """허브의 명령 이력을 조회한다."""
        return self.telemetry_repository.get_command_logs(hub_id, limit)
