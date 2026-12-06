"""application · Usecase — 관리자가 허브 하나에 보낸 명령 이력을 읽는다."""

from datetime import datetime
from typing import Callable
from uuid import UUID

from app.common.clock import utc_now
from app.common.error import AppException, DeviceErrorCode
from app.core.application.device.result.command_log_result import CommandLogResult
from app.core.domain.services.device.hub_service import HubService
from app.core.ports.repositories.device_command_log_repository import DeviceCommandLogRepository
from app.core.ports.repositories.store_scope import ANY_STORE


class GetHubCommandLogsUsecase:
    """허브의 명령을 최신순으로 준다. 에어컨이 없는 설정 · 화이트리스트 명령도 담긴다.

    매장 명령 로그(`GetCommandsLogsUsecase`)와 같은 Result 모양이다. 매장 명령 로그는 에어컨으로
    매장에 닿아 설정 명령이 안 잡히므로, 설정 명령의 상태는 여기서 본다.
    """

    def __init__(
        self,
        hub_service: HubService,
        device_command_log_repository: DeviceCommandLogRepository,
        clock: Callable[[], datetime] = utc_now,
    ):
        self.hub_service = hub_service
        self.device_command_log_repository = device_command_log_repository
        self.clock = clock

    def execute(self, *, hub_id: UUID, limit: int) -> list[CommandLogResult]:
        """허브의 명령을 최신순으로 `limit` 건 준다.

        1. 허브를 찾는다
        2. 그 허브로 보낸 명령을 읽는다. 허브 하나로 이미 좁혔으니 매장 조건은 걸지 않는다(`ANY_STORE`)
        3. 같은 시각 하나로 만료를 판정해 화면에 보낼 모양으로 옮긴다

        Raises:
            AppException: 그 허브가 없으면 HUB_NOT_FOUND.
        """
        # 1
        hub = self.hub_service.get_by_id(hub_id)
        if hub is None:
            raise AppException(DeviceErrorCode.HUB_NOT_FOUND)
        # 2
        commands = self.device_command_log_repository.find_all(store_id=ANY_STORE, hub_id=hub.id, limit=limit)
        # 3. 항목마다 시계를 읽으면 같은 목록 안에서 만료 기준이 조금씩 달라진다.
        now = self.clock()
        return [CommandLogResult.of(command, now=now) for command in commands]
