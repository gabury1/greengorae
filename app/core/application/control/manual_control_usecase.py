"""수동 에어컨 제어 유스케이스.

목적: 관리자가 대시보드에서 특정 에어컨에 IR 명령(전원/모드/온도/풍량/스윙)을 직접 내릴 때
그 요청을 받아 검증→기록→허브 발행→상태확정까지 하나의 흐름으로 처리한다.

핵심 책임:
- 대상 에어컨 존재 확인, 명령 레코드 생성, 발행 성공/실패에 따른 command 상태 마킹.
- 발행 실패를 삼켜 FE에 안전한 사유(PUBLISH_FAILED_REASON)로 남기고 FAILED로 응답.

주요 협력자:
- repo(정본 포트): 명령 레코드 생성 / SENT·FAILED 마킹.
- queries(조회 포트): 에어컨+IR 노드+허브를 조인한 수동 제어 대상 조회.
- command_service(발행 포트): 허브로 Command 리스트 전송.
- 도메인: DeviceCommand(발행 정본 — 여기서 `issue` 로 세워 정본 포트에 넘긴다),
  Command(IR 페이로드 계약·빌더), DashboardManualControlResult(결과 값객체).
- 포트: DashboardSession(인증된 관리자 신원).
"""

import logging
from datetime import datetime
from typing import Callable
from uuid import UUID

from uuid6 import uuid7

from app.common.clock import utc_now
from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models import DashboardManualControlResult
from app.core.domain.models.device.device_command import DeviceCommand
from app.core.domain.models.device.enums.command_source import CommandSource
from app.core.domain.models.device.enums.command_type import CommandType
from app.core.ports.external.dashboard_auth import DashboardSession
from app.core.ports.contracts.command import Command
from app.core.ports.queries.device_command_queries import DeviceCommandQueries
from app.core.ports.repositories.device_command_repository import DeviceCommandRepository

logger = logging.getLogger(__name__)

# DB error_message는 FE 노출 경로다 — raw 예외(SQL 조각 등) 대신 고정 사유만 저장
PUBLISH_FAILED_REASON = "허브로 명령을 전송하지 못했습니다"


# TODO : device 도메인으로 이관 예정
class ManualControlUsecase:
    ALLOWED_POWER = {"ON", "OFF"}
    ALLOWED_MODES = {"COOL", "HEAT", "DRY", "FAN", "AUTO"}
    ALLOWED_FAN = {"AUTO", "LOW", "MEDIUM", "HIGH"}
    ALLOWED_SWING = {"ON", "OFF"}

    def __init__(
        self,
        repo: DeviceCommandRepository,
        queries: DeviceCommandQueries,
        command_service,
        clock: Callable[[], datetime] = utc_now,
    ):
        # 정본(상태를 바꾸는 것)과 조회(조인 투영)를 서로 다른 포트로 받는다 —
        # 한 어댑터가 둘을 함께 만족해도 계약은 갈라둔다.
        self.repo = repo
        self.queries = queries
        self.command_service = command_service
        # 시각은 usecase 가 읽어 도메인으로 내려보낸다(clock 규약 §2·§3).
        # ⚠️ 이 값은 `device_commands` 의 어느 컬럼에도 저장되지 않는다 — `created_at` 은
        # `server_default now()`, `expires_at` 은 어댑터의 `now() + TTL` 로 둘 다 DB
        # 시계다(§6). `DeviceCommand.issue` 가 `now` 를 요구하므로 엔티티를 세우려면
        # 읽어야 할 뿐이다.
        self.clock = clock

    async def execute(
        self,
        store_id: str,
        request,
        admin: DashboardSession,
    ) -> DashboardManualControlResult:
        # 존재 확인이 먼저 — 없는 에어컨이면 레코드도 발행도 시작하지 않고 즉시 404성 에러
        target = self.queries.get_dashboard_manual_control_target(store_id, request.aircon_id)
        if target is None:
            raise AppException(DeviceErrorCode.DASHBOARD_AIRCON_NOT_FOUND)

        # 페이로드 확정 후 레코드 생성 — 발행 전에 먼저 기록해 "접수됨" 상태를 남긴다(발행 실패 추적 가능)
        payload = self._build_ir_send_payload(request)
        # 생성 정본은 엔티티 팩토리다 — 식별자(uuid7) 발급과, 저장 제약
        # (`ck_device_commands_ir_target` 의 에어컨 타겟 필수 ·
        # `ck_device_commands_manual_source` 의 MANUAL 지시자 필수)을 저장 전에 거는
        # 사전 검증이 거기 있다. 타겟 식별자는 방금 조회한 대상(DB 값)에서 가져온다 —
        # 요청 문자열이 아니라 DB 가 준 값이 정본이다.
        # ⚠️ `ttl` 을 **일부러 주지 않는다**: `expires_at` 은 DB 시계 기준 TTL 이라
        # 저장소가 `now() + command_ack_ttl_seconds` 로 찍고 엔티티 값을 안 쓴다
        # (clock 규약 §6 · 어댑터 INSERT 주석). 설정 소유자를 usecase 로 올리는 것은
        # 그 컬럼을 앱 시계로 옮길 때의 일이고, 오늘 그 판정은 "옮기지 않는다"이다.
        # 이름을 `command` 로 두지 않는다 — 아래 발행 단계의 `Command`(와이어 계약)와
        # 이름이 겹치면 한 함수 안에서 같은 이름이 두 타입을 가리키고, 둘 다 `payload` 를
        # 갖고 있어 잘못 쓴 쪽이 조용히 통과한다.
        # 시각을 한 번만 읽는다 — 발행과 (실패 시) 실패 마킹이 같은 값을 쓴다.
        now = self.clock()
        issued = DeviceCommand.issue(
            command_type=CommandType.IR_SEND,
            payload=payload,
            source=CommandSource.MANUAL,
            now=now,
            aircon_id=UUID(target.aircon_id),
            node_id=UUID(target.ir_node_id),
            hub_id=UUID(target.hub_id),
            member_id=UUID(admin.member_id),
        )
        stored = self.repo.create(issued)
        # 상관관계 id 는 **여기서** 만든다. 전에는 저장소가 uuid 하나를 만들어 돌려줬는데,
        # 그 값은 어느 테이블에도 안 들어간다 — 영속과 무관한 값이라 영속 어댑터가 만들
        # 이유가 없다. 응답 필드는 그대로라 wire 는 안 바뀐다.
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
                        "aircon_id": str(request.aircon_id),
                        "control_request_id": str(control_request_id),
                        "power": request.power,
                        "target_temp_c": request.target_temp_c,
                    },
                }
            },
        )

        # MQTT 계층은 MAC 기반 — UUID로 발행하면 허브가 못 받는다
        command = Command(
            target=target.ir_node_mac,
            type="IR_SEND",
            payload=payload,
        )

        try:
            await self.command_service.send_command(target.hub_mac, [command])
        except Exception:
            # 발행 실패는 예외로 터뜨리지 않고 삼킨다 — 레코드는 이미 존재하므로 FAILED로 확정하고
            # FE에는 고정 사유만 저장해(원인 SQL/예외 누설 방지) 정상 응답으로 결과를 돌려준다.
            logger.exception(
                "manual control publish failed: store=%s aircon=%s command=%s",
                store_id,
                request.aircon_id,
                str(stored.id),
            )
            # 정본 U 로 간다 — 전이 판정은 엔티티가 진다. 구 `mark_failed` 는 `WHERE id`
            # 하나로 상태를 덮어써 **이미 ACK 된 명령까지 FAILED 로 되돌렸다.**
            status = "FAILED"
            try:
                self.repo.update(
                    stored.id,
                    lambda command: command.fail(PUBLISH_FAILED_REASON, now=now),
                )
            except AppException as transition:
                if transition.error_code is not DeviceErrorCode.COMMAND_TRANSITION_FORBIDDEN:
                    raise
                # 발행이 예외로 끝났는데 그 사이 ACK 가 도착해 명령이 이미 종착했다.
                # 옛 슬롯은 이 행을 FAILED 로 덮어써 **도착한 명령을 실패로 뒤집었다.**
                # 지금은 엔티티가 거절하므로 그 덮어쓰기가 없다.
                # ⚠️ 화면에는 PENDING 으로 답한다 — 이 자리에서 확정 상태(ACKED/EXPIRED)를
                #    말하려면 조회가 하나 더 필요하고 그건 별건이다. 적어도 **거짓말은 안 한다.**
                logger.warning(
                    "manual control publish failed but the command had already settled: command=%s",
                    str(stored.id),
                )
                status = "PENDING"
            return DashboardManualControlResult(
                control_request_id=control_request_id,
                command_id=str(stored.id),
                status=status,
            )

        # 발행 성공 = "보냈다"까지만 보장 — 허브 실제 반영은 비동기라 여기선 PENDING으로 남긴다.
        # 정본 U 로 간다. 구 `mark_sent` 슬롯은 `WHERE id` 하나로 상태를 덮어써 **이미 ACK 된
        # 명령까지 SENT 로 되돌렸다** — 여기서 그 경쟁이 실제로 일어난다(publish 는 끝났는데
        # 그 응답보다 허브 ACK 가 먼저 도착할 수 있다). 이제 엔티티가 거절한다.
        try:
            self.repo.update(
                stored.id,
                lambda issued_command: issued_command.mark_sent(now=now, mqtt_cmd_id=command.cmd_id),
            )
        except AppException as transition:
            if transition.error_code is not DeviceErrorCode.COMMAND_TRANSITION_FORBIDDEN:
                raise
            # 나가긴 나갔는데 그 사이 ACK 가 먼저 도착해 명령이 이미 종착했다.
            # 옛 슬롯은 그 행을 SENT 로 되돌려 `acked_at` 이 남은 `SENT` 행을 만들었다
            # (저장 제약 `ck_device_commands_acked_at` 은 `status != 'ACKED'` 면 무조건
            #  통과라 DB 도 안 막았다). 지금은 덮어쓰지 않고 그대로 둔다.
            logger.warning(
                "manual control was acked before the send could be recorded: command=%s",
                str(stored.id),
            )
        return DashboardManualControlResult(
            control_request_id=control_request_id,
            command_id=str(stored.id),
            status="PENDING",
        )

    @staticmethod
    def _build_ir_send_payload(request) -> dict:
        # 화이트리스트 검증 — 허용 집합 밖 값/범위 이탈은 발행 전에 일괄 INVALID로 차단
        if request.power not in ManualControlUsecase.ALLOWED_POWER:
            raise AppException(DeviceErrorCode.DASHBOARD_INVALID_CONTROL_PAYLOAD)
        if request.mode is not None and request.mode not in ManualControlUsecase.ALLOWED_MODES:
            raise AppException(DeviceErrorCode.DASHBOARD_INVALID_CONTROL_PAYLOAD)
        # 0<temp<40: 섭씨 상식 범위 밖(0·40 포함)은 오입력으로 간주해 배제
        if request.target_temp_c is not None and not 0 < request.target_temp_c < 40:
            raise AppException(DeviceErrorCode.DASHBOARD_INVALID_CONTROL_PAYLOAD)
        if request.fan is not None and request.fan not in ManualControlUsecase.ALLOWED_FAN:
            raise AppException(DeviceErrorCode.DASHBOARD_INVALID_CONTROL_PAYLOAD)
        if request.swing is not None and request.swing not in ManualControlUsecase.ALLOWED_SWING:
            raise AppException(DeviceErrorCode.DASHBOARD_INVALID_CONTROL_PAYLOAD)

        # 검증은 위에서 끝 — payload 직렬화만 팩토리 경유(TG-140: 문자열→bool/uint 계약 한 곳에서).
        # ALLOWED_MODES/ALLOWED_FAN 값이 곧 팩토리 매핑 키다("COOL","MEDIUM" 등 그대로 대응).
        # request.power("ON"/"OFF")·swing("ON"/"OFF")은 팩토리가 bool로, None 필드는 생략한다.
        # target은 여기선 payload만 필요해 미사용 — 실제 MAC은 execute()에서 Command에 넣는다.
        return Command.build_ir_command(
            target="",
            power=request.power,
            temp=request.target_temp_c,
            mode=request.mode,
            fan=request.fan,
            swing=request.swing,
        ).payload
