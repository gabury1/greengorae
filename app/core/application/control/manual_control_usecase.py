"""application · Usecase — 관리자가 대시보드에서 에어컨에 IR 명령 한 건을 직접 내린다.

요청을 검증해 명령 레코드를 남기고, 허브로 발행한 뒤 그 결과를 레코드에 확정한다. 여기가
지는 것은 그 **순서**이고, 무엇이 유효한 명령인지(`Command`)와 어떤 상태 전이가 허용되는지
(`DeviceCommand`)는 각자 제 주인이 진다.

- 대상 조회 → 페이로드 확정 → 레코드 생성 → 허브 발행 → 상태 확정 순으로 간다.
- 상태 전이 판정은 `DeviceCommand` 엔티티가 진다. 여기서는 그 거절을 받아 화면에 뭐라고
  답할지만 정한다.
- NOTICE **트랜잭션을 열지 않는데 쓰기가 둘이다**(생성 · 확정). 그래서 "명령은 나갔는데
  기록은 PENDING" 창이 실재한다 — 발행이 그 사이에 있어 한 트랜잭션으로 묶을 수도 없다
  (외부로 나간 것은 롤백되지 않는다). 하나로 묶는 판은 별건이다.
- NOTICE **발행 실패를 예외로 올리지 않는다.** 레코드는 이미 남았으므로 FAILED 로 확정하고
  정상 응답으로 결과를 돌려준다 — 화면이 무엇이 일어났는지 알아야 하기 때문이다.
- NOTICE **발행과 ACK 는 경쟁한다.** 발행 응답보다 허브 ACK 가 먼저 도착할 수 있어, 상태를
  확정하려는 순간 명령이 이미 종착해 있을 수 있다. 그때는 덮어쓰지 않는다.
"""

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
from app.core.domain.services.device.command_service import CommandService
from app.core.ports.contracts.command import Command
from app.core.ports.external.dashboard_auth import DashboardSession
from app.core.ports.queries.device_command_queries import DeviceCommandQueries
from app.core.ports.repositories.device_command_repository import DeviceCommandRepository

logger = logging.getLogger(__name__)

# DB `error_message` 는 화면까지 나가는 값이다 — raw 예외(SQL 조각 등) 대신 고정 사유만 남긴다.
PUBLISH_FAILED_REASON = "허브로 명령을 전송하지 못했습니다"


class ManualControlResult(BaseModel):
    """`ManualControlUsecase.execute` 의 반환 — 명령 접수증."""

    # 이 요청 한 번을 가리키는 값. 어느 테이블에도 안 들어가고 로그와 응답에만 산다.
    control_request_id: str
    command_id: str  # 저장된 `device_commands` 행의 uuid7
    # PENDING(발행됨 — 허브 반영은 비동기라 여기서 성공을 말하지 않는다) ·
    # FAILED(발행 실패). 발행이 실패했는데 그 사이 ACK 가 도착했으면 PENDING 이다.
    status: str


class ManualControlUsecase:
    def __init__(
        self,
        device_command_repository: DeviceCommandRepository,
        device_command_queries: DeviceCommandQueries,
        command_service: CommandService,
        clock: Callable[[], datetime] = utc_now,
    ):
        # 정본(상태를 바꾸는 것)과 조회(조인 투영)를 서로 다른 포트로 받는다 — 한 어댑터가
        # 둘을 함께 만족해도 계약은 갈라 둔다.
        self.device_command_repository = device_command_repository
        self.device_command_queries = device_command_queries
        self.command_service = command_service
        # NOTICE 여기서 읽은 값은 `device_commands` 의 어느 컬럼에도 저장되지 않는다 —
        # `created_at` 은 `server_default now()`, `expires_at` 은 어댑터의 `now() + TTL` 로
        # 둘 다 DB 시계다. `DeviceCommand.issue` 가 `now` 를 요구해 읽을 뿐이다.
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
        """명령 한 건을 접수해 허브로 내보낸다.

        1. 대상(에어컨 + IR 노드 + 허브)을 조회한다. 없으면 아무것도 시작하지 않는다.
        2. 요청을 검증해 IR 페이로드를 확정한다.
        3. `DeviceCommand.issue` 로 레코드를 세워 저장한다 — **발행 전에** 남겨야 발행이
           실패해도 추적된다.
        4. 허브로 발행한다.
        5. 결과를 레코드에 확정한다(성공이면 SENT, 실패면 FAILED).

        Args:
            store_id: 매장 식별자. 대상 조회의 경계이자 남의 매장 에어컨을 막는 자리다.
            aircon_id: 명령을 받을 에어컨.
            admin: 인증된 관리자. `MANUAL` 명령은 지시자가 반드시 있어야 한다(저장 제약).
            power: `"ON"` · `"OFF"`. **유일한 필수 필드**다 — 끄기는 이것 하나로 표현된다.
            target_temp_c: 목표 온도. 없으면 페이로드에서 빠져 에어컨이 현 설정을 유지한다.
            mode: 운전 모드. fan: 풍량. swing: 스윙. 각각 없으면 그 필드를 안 건드린다.
        Returns:
            접수증. `status` 는 `PENDING`(발행됨) 또는 `FAILED`(발행 실패)다.
        Raises:
            AppException: 대상이 없으면 `DASHBOARD_AIRCON_NOT_FOUND`, 요청이 허용 범위
                밖이면 `DASHBOARD_INVALID_CONTROL_PAYLOAD`.
        """
        target = self.device_command_queries.get_manual_control_target(store_id, aircon_id)
        # 판정은 엔티티가 진다 — 여기서는 물어보고, 그 답을 화면에 뭐라고 낼지만 정한다.
        # NOTICE 밖으로는 아직 404 하나로 나간다. 이유를 가르려면 새 에러코드가 wire 로 나가고
        # 대시보드가 그것을 그릴 수 있어야 해서, 그 확인 전까지는 로그로만 남긴다.
        unreachable = DeviceCommand.why_unreachable(
            aircon_found=target is not None,
            aircon_status=target.aircon_status if target else None,
            ir_node_status=target.ir_node_status if target else None,
            hub_status=target.hub_status if target else None,
        )
        if unreachable is not None:
            logger.info(
                "수동 제어 대상이 아니다",
                extra={
                    "_obs": {
                        "event": "manual_control_unreachable",
                        "log_group": "control",
                        "payload": {
                            "store_id": str(store_id),
                            "aircon_id": str(aircon_id),
                            "reason": unreachable.value,
                        },
                    }
                },
            )
            raise AppException(DeviceErrorCode.DASHBOARD_AIRCON_NOT_FOUND)

        # MQTT 계층은 MAC 기반이다 — UUID 로 발행하면 허브가 못 받는다. 무엇이 유효한 IR
        # 명령인지는 이 팩토리가 지고, 어긋나면 여기서 거절돼 레코드도 안 남는다.
        wire_command = Command.build_ir_command(
            target.ir_node_mac,
            power=power,
            temp=target_temp_c,
            mode=mode,
            fan=fan,
            swing=swing,
        )
        # 시각을 한 번만 읽는다 — 발행과 (실패 시) 실패 마킹이 같은 값을 써야 한다.
        now = self.clock()
        # 타겟 식별자는 방금 조회한 대상에서 가져온다 — 요청 문자열이 아니라 DB 가 준 값이
        # 정본이다. `ttl` 을 일부러 안 준다: `expires_at` 은 저장소가 DB 시계로 찍는다.
        issued_command = self.device_command_repository.create(
            DeviceCommand.issue(
                command_type=CommandType.IR_SEND,
                payload=wire_command.payload,
                source=CommandSource.MANUAL,
                now=now,
                aircon_id=UUID(target.aircon_id),
                node_id=UUID(target.ir_node_id),
                hub_id=UUID(target.hub_id),
                member_id=UUID(admin.member_id),
            )
        )
        # 상관관계 id 는 여기서 만든다. 어느 테이블에도 안 들어가는 값이라 영속 어댑터가
        # 만들 이유가 없다.
        control_request_id = str(uuid7())

        logger.info(
            "수동 제어 접수",
            extra={
                "_obs": {
                    "event": "manual_control",
                    "log_group": "control",
                    "payload": {
                        "admin_id": str(admin.member_id),
                        "store_id": str(store_id),
                        "aircon_id": str(aircon_id),
                        "control_request_id": control_request_id,
                        "power": power,
                        "target_temp_c": target_temp_c,
                    },
                }
            },
        )

        try:
            await self.command_service.send_command(target.hub_mac, [wire_command])
        except Exception:
            logger.exception(
                "manual control publish failed: store=%s aircon=%s command=%s",
                store_id,
                aircon_id,
                str(issued_command.id),
            )
            status = "FAILED"
            try:
                self.device_command_repository.update(
                    issued_command.id,
                    lambda command: command.fail(PUBLISH_FAILED_REASON, now=now),
                )
            except AppException as refused:
                if refused.error_code is not DeviceErrorCode.COMMAND_TRANSITION_FORBIDDEN:
                    raise
                # 발행이 예외로 끝났는데 그 사이 ACK 가 도착해 명령이 이미 종착했다. 덮어쓰지
                # 않는다 — 옛 판본은 `WHERE id` 하나로 덮어써 도착한 명령을 실패로 되돌렸다.
                # 그 확정 상태(ACKED/EXPIRED)를 여기서 말하려면 조회가 하나 더 필요하고 그건
                # 별건이다. 적어도 거짓말은 안 한다 — FAILED 대신 PENDING 으로 답한다.
                logger.warning(
                    "manual control publish failed but the command had already settled: command=%s",
                    str(issued_command.id),
                )
                status = "PENDING"
            return ManualControlResult(
                control_request_id=control_request_id,
                command_id=str(issued_command.id),
                status=status,
            )

        try:
            self.device_command_repository.update(
                issued_command.id,
                lambda command: command.mark_sent(now=now, mqtt_cmd_id=wire_command.cmd_id),
            )
        except AppException as refused:
            if refused.error_code is not DeviceErrorCode.COMMAND_TRANSITION_FORBIDDEN:
                raise
            # 나가긴 나갔는데 그 사이 ACK 가 먼저 도착해 이미 종착했다. 그대로 둔다 — 옛
            # 판본은 SENT 로 되돌려 `acked_at` 이 남은 SENT 행을 만들었다(저장 제약도 그건
            # 안 막는다).
            logger.warning(
                "manual control was acked before the send could be recorded: command=%s",
                str(issued_command.id),
            )

        # 발행 성공은 "보냈다"까지만 보장한다 — 허브 반영은 비동기다.
        return ManualControlResult(
            control_request_id=control_request_id,
            command_id=str(issued_command.id),
            status="PENDING",
        )


