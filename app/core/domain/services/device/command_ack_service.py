"""domain · Service — 허브가 돌려준 ACK 로 명령을 끝낸다."""

import logging
from datetime import datetime
from uuid import UUID

from app.common.clock import utc_now
from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device.enums.command_type import CommandType
from app.core.domain.models.device.values.hub_whitelist_report import HubWhitelistReport
from app.core.ports.repositories.device_command_repository import DeviceCommandRepository

logger = logging.getLogger(__name__)

# 장치가 준 원문을 싣지 않는다. 이 값은 운영자 화면까지 나간다.
_ACK_FAILURE_REASON = "MQTT ACK reported failure"


class CommandAckService:
    def __init__(self, device_command_repository: DeviceCommandRepository):
        self.device_command_repository = device_command_repository

    def process_ack(self, hub_id: str, cmd_id: int, success: bool):
        """ACK 하나로 그 명령을 끝낸다.

        Args:
            hub_id: ACK 를 보낸 허브의 MAC.
            cmd_id: 허브가 돌려준 명령 번호. 기록할 때 매긴 `cmd_id` 칸 값이다.
            success: 허브가 명령을 수행했는가. 거짓이면 명령을 FAILED 로 둔다.
        Returns:
            없다. 모르는 명령이거나 이미 끝난 명령이면 WARNING 로그만 남긴다.
        Raises:
            AppException: 찾은 명령이 갱신 전에 사라지면 DeviceErrorCode.COMMAND_NOT_FOUND.
        """
        # 옛 구독기는 usecase 를 거치지 않으므로 시계를 여기서 읽는다.
        now = utc_now()
        # NOTE 조회와 갱신이 두 트랜잭션이다. 그 사이에 명령이 끝나도 update 의 FOR UPDATE 와
        #      엔티티 가드가 다시 판정한다.
        command = self.device_command_repository.find_latest(hub_mac=hub_id, cmd_id=cmd_id)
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

    def process_whitelist_report(self, hub_id: UUID, report: dict, *, now: datetime) -> None:
        """허브의 화이트리스트 상태 보고로 그 허브의 `SET_WHITELIST` 명령을 끝낸다.

        화이트리스트 메시지에는 ACK 가 없다. 허브가 확정한 revision(`HubWhitelistReport.confirmed_revision`)
        이 있으면, 그 허브의 열린 화이트리스트 명령 중 revision 이 그 값 이하인 것을 ACKED 로 둔다.
        더 큰 revision 은 아직 확정되지 않았으니 그대로 둔다.

        Args:
            hub_id: 보고를 보낸 허브.
            report: 허브가 보낸 `whitelist` 객체 원문.
            now: 처리 시각.
        Raises:
            AppException: 고르는 사이 명령이 사라지면 DeviceErrorCode.COMMAND_NOT_FOUND.
        """
        confirmed = HubWhitelistReport.from_raw(report).confirmed_revision
        if confirmed is None:
            return
        for command in self.device_command_repository.find_open(
            hub_id=hub_id, command_type=CommandType.SET_WHITELIST
        ):
            if command.payload["revision"] > confirmed:
                continue
            try:
                self.device_command_repository.update(command.id, lambda acked: acked.mark_acked(now=now))
            except AppException as transition:
                if transition.error_code is not DeviceErrorCode.COMMAND_TRANSITION_FORBIDDEN:
                    raise
                # 고른 뒤 다른 길(다른 보고 · 와치독)이 먼저 끝냈다.
