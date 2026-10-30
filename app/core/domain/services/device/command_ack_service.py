"""domain · Service — 허브가 돌려준 ACK 가 명령을 무엇으로 종착시키는가."""

import logging
from datetime import datetime, timezone

from app.common.error import AppException, DeviceErrorCode
from app.core.ports.repositories.device_command_repository import DeviceCommandRepository
from app.core.ports.repositories.telemetry_repository import TelemetryRepository

logger = logging.getLogger(__name__)

# 장치가 준 원문을 싣지 않는다. 이 값은 운영자 화면까지 나간다.
_ACK_FAILURE_REASON = "MQTT ACK reported failure"


class CommandAckService:
    def __init__(
        self,
        device_command_repository: DeviceCommandRepository,
        telemetry_repository: TelemetryRepository,
    ):
        self.device_command_repository = device_command_repository
        self.telemetry_repository = telemetry_repository

    def process_ack(self, hub_id: str, cmd_id: int, success: bool):
        """ACK 하나로 명령 이력과 명령을 함께 종착시킨다.

        Args:
            hub_id: ACK 를 보낸 허브의 MAC.
            cmd_id: 허브가 돌려준 브로커 명령 번호(`mqtt_cmd_id`).
            success: 허브가 명령을 수행했는가. 거짓이면 명령을 FAILED 로 둔다.
        Returns:
            없다. 모르는 명령이거나 이미 끝난 명령이면 WARNING 로그만 남긴다.
        Raises:
            AppException: 찾은 명령이 갱신 전에 사라지면 DeviceErrorCode.COMMAND_NOT_FOUND.
        """
        # 옛 구독기는 usecase 를 거치지 않으므로 시계를 여기서 읽는다.
        now = datetime.now(timezone.utc)
        self.telemetry_repository.settle(
            hub_id=hub_id,
            cmd_id=cmd_id,
            outcome="success" if success else "fail",
            now=now,
        )
        # NOTE 조회와 갱신이 두 트랜잭션이다. 그 사이에 명령이 끝나도 update 의 FOR UPDATE 와
        #      엔티티 가드가 다시 판정한다.
        command = self.device_command_repository.find_latest(hub_mac=hub_id, mqtt_cmd_id=cmd_id)
        if command is None:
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
            # 이미 끝난 명령에 ACK 가 또 왔다(재전송 · 중복 배달).
            logger.warning(
                "ack arrived for a command that had already settled: hub=%s cmd_id=%s status=%s",
                hub_id,
                cmd_id,
                command.status.value,
            )
