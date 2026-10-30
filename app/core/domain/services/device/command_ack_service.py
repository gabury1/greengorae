"""domain · Service — 허브가 돌려준 ACK 가 명령을 무엇으로 종착시키는가."""

import logging
from datetime import datetime, timezone

from app.common.error import AppException, DeviceErrorCode
from app.core.ports.repositories.device_command_repository import DeviceCommandRepository
from app.core.ports.repositories.telemetry_repository import TelemetryRepository

logger = logging.getLogger(__name__)

# ACK 가 실패를 알렸을 때 남기는 고정 사유. 브로커/장치가 준 원문을 그대로 싣지 않는다 —
# 이 값은 운영자 화면까지 나가므로 내부 문자열이 새면 안 된다.
_ACK_FAILURE_REASON = "MQTT ACK reported failure"


class CommandAckService:
    """ACK 정착 도메인 서비스. 발행을 모른다 — 저장소 둘만 받는다.

    부르는 곳은 둘이다. 앱 안 옛 구독기(`container.py` 의 `subscriber.on_ack`)와 저장 워커
    usecase(`store_report_batch_usecase.py`). 규칙은 이 본문 한 벌이다.
    """

    def __init__(
        self,
        device_command_repository: DeviceCommandRepository,
        telemetry_repository: TelemetryRepository,
    ):
        self.device_command_repository = device_command_repository
        self.telemetry_repository = telemetry_repository

    def process_ack(self, hub_id: str, cmd_id: int, success: bool):
        """ACK 수신 시 명령 상태를 업데이트한다 (pending → success/fail).

        `success: bool` 은 **이 서비스의 경계에서 끝난다.** MQTT 구독자가 넘기는 와이어
        모양이라 여기 계약은 그대로 두고, 저장소 포트에는 어휘(`CommandLogOutcome`)로 번역해
        내린다 — bool 플래그가 두 업무 전이를 가르던 것을 없애는 것이 원자 `settle` 의 취지다.
        `device_commands` 쪽은 정본 R+U 를 탄다 — bool 을 여기서 두 엔티티 행위
        (`mark_acked` / `fail`)로 갈라 내린다. 갈래도, 끝난 명령을 되돌리지 못하게 막는
        가드도 SQL 이 아니라 엔티티가 진다.
        """
        # 시각은 여기서 한 번 읽어 포트로 내린다 — 어댑터·포트는 시계를 주입받지 않는다
        # (clock 규약 §3). 옛 구독기 콜백은 usecase 를 안 거쳐 §2 의 "usecase 생성자 주입"을
        # 쓸 자리가 없고, 저장 워커 usecase 는 거치지만 두 길이 본문 하나를 쓰도록 시계도
        # 여기서 읽는다(래칫 `_WALL_CLOCK_READS` 가 그 수를 동결한다).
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
