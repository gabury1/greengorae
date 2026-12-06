"""application · Usecase — 관리자가 대시보드에서 에어컨에 IR 명령 한 건을 직접 내린다."""

import logging
from datetime import datetime
from typing import Callable, Optional
from uuid import UUID

from pydantic import BaseModel
from uuid6 import uuid7

from app.common.clock import utc_now
from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device.device_command import DeviceCommand
from app.core.domain.models.device.enums.command_source import CommandSource
from app.core.domain.models.device.enums.command_type import CommandType
from app.core.domain.services.device.command_dispatch_service import CommandDispatchService
from app.core.domain.services.device.command_number_service import CommandNumberService
from app.core.ports.contracts.command import Command
from app.core.ports.external.dashboard_auth import DashboardSession
from app.core.ports.queries.device_command_queries import DeviceCommandQueries

logger = logging.getLogger(__name__)


class ManualControlResult(BaseModel):
    """`ManualControlUsecase.execute` 의 반환 — 명령 접수증."""

    # 이 요청 한 번을 가리키는 값. 어느 테이블에도 안 들어가고 로그와 응답에만 산다.
    control_request_id: str
    command_id: str  # 저장된 `device_commands` 행의 uuid7
    # 늘 PENDING(접수됨). 발행은 제어 워커가 하고, 나갔는지는 매장 명령 로그로 본다.
    status: str


class ManualControlUsecase:
    """요청을 검증해 번호를 실은 명령 행을 남기고 제어 워커에게 넘긴다."""

    def __init__(
        self,
        device_command_queries: DeviceCommandQueries,
        command_number_service: CommandNumberService,
        command_dispatch_service: CommandDispatchService,
        clock: Callable[[], datetime] = utc_now,
    ):
        self.device_command_queries = device_command_queries
        self.command_number_service = command_number_service
        self.command_dispatch_service = command_dispatch_service
        self.clock = clock

    async def execute(
        self,
        *,
        store_id: str,
        aircon_id: str,
        admin: DashboardSession,
        power: str,
        target_temp_c: Optional[float] = None,
        mode: Optional[str] = None,
        fan: Optional[str] = None,
        swing: Optional[str] = None,
    ) -> ManualControlResult:
        """명령 한 건을 접수한다.

        1. 대상을 조회해 보낼 수 있는지 본다. 못 보내면 아무것도 시작하지 않는다.
        2. `Command.build_ir_command` 로 IR 명령 본문을 만든다. 값이 허용 범위 밖이면 거기서 거절한다
        3. 허브별 번호를 받아 `DeviceCommand.issue` 로 명령 행을 만든다.
        4. 기록하고 제어 워커에게 넘긴다(`CommandDispatchService`). 큐에 못 넣어도 기록은 남고,
           안 나간 명령은 와치독이 다시 넣는다.

        Args:
            store_id: 매장 식별자. 대상 조회의 경계이자 남의 매장 에어컨을 막는 자리다.
            aircon_id: 명령을 받을 에어컨.
            admin: 인증된 관리자. `MANUAL` 명령은 지시자가 반드시 있어야 한다(저장 제약).
            power: `"ON"` · `"OFF"`. **유일한 필수 필드**다 — 끄기는 이것 하나로 표현된다.
            target_temp_c: 목표 온도. 없으면 페이로드에서 빠져 에어컨이 현 설정을 유지한다.
            mode: 운전 모드. fan: 풍량. swing: 스윙. 각각 없으면 그 필드를 안 건드린다.
        Returns:
            접수증. `status` 는 늘 `PENDING` 이다.
        Raises:
            AppException: 대상이 없으면 `DASHBOARD_AIRCON_NOT_FOUND`, 요청이 허용 범위
                밖이면 `DASHBOARD_INVALID_CONTROL_PAYLOAD`.
        """
        # 1. 보낼 수 있는 대상인가
        target = self.device_command_queries.get_manual_control_target(store_id, aircon_id)
        unreachable = DeviceCommand.why_unreachable(
            aircon_found=target is not None,
            aircon_status=target.aircon_status if target else None,
            ir_node_status=target.ir_node_status if target else None,
            hub_status=target.hub_status if target else None,
        )
        if unreachable is not None:
            self.observe(
                "manual_control_unreachable",
                "수동 제어 대상이 아니다",
                store_id=str(store_id),
                aircon_id=str(aircon_id),
                reason=unreachable.value,
            )
            raise AppException(DeviceErrorCode.DASHBOARD_AIRCON_NOT_FOUND)

        # 2. 값이 허용 범위 밖이면 이 팩토리가 거절한다
        wire_command = Command.build_ir_command(
            target.ir_node_mac,
            power=power,
            temp=target_temp_c,
            mode=mode,
            fan=fan,
            swing=swing,
        )

        # 3. 번호를 실은 명령 행을 만든다
        command = DeviceCommand.issue(
            command_type=CommandType.IR_SEND,
            payload=wire_command.payload,
            source=CommandSource.MANUAL,
            now=self.clock(),
            aircon_id=UUID(target.aircon_id),
            node_id=UUID(target.ir_node_id),
            hub_id=UUID(target.hub_id),
            member_id=UUID(admin.member_id),
            store_id=UUID(store_id),
            cmd_id=self.command_number_service.next(hub_mac=target.hub_mac),
            hub_mac=target.hub_mac,
        )

        # 4. 기록하고 제어 워커에게 넘긴다
        stored = await self.command_dispatch_service.dispatch(command)
        control_request_id = str(uuid7())
        self.observe(
            "manual_control",
            "수동 제어 접수",
            admin_id=str(admin.member_id),
            store_id=str(store_id),
            aircon_id=str(aircon_id),
            control_request_id=control_request_id,
            power=power,
            target_temp_c=target_temp_c,
        )
        return ManualControlResult(
            control_request_id=control_request_id,
            command_id=str(stored.id),
            status="PENDING",
        )

    @staticmethod
    def observe(event: str, message: str, **payload) -> None:
        """관측 payload 를 한 모양으로 싣는다 — 흐름 한가운데서 18줄을 먹던 것을 한 줄로."""
        logger.info(message, extra={"_obs": {"event": event, "log_group": "control", "payload": payload}})
