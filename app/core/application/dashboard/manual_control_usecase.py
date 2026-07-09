import logging

from app.common.error import AppException, DashboardErrorCode
from app.core.domain.models import DashboardManualControlResult
from app.core.ports.dashboard_auth import DashboardAdminSession
from app.core.ports.models import Command

logger = logging.getLogger(__name__)

# DB error_message는 FE 노출 경로다 — raw 예외(SQL 조각 등) 대신 고정 사유만 저장
PUBLISH_FAILED_REASON = "허브로 명령을 전송하지 못했습니다"


class ManualControlUsecase:
    ALLOWED_POWER = {"ON", "OFF"}
    ALLOWED_MODES = {"COOL", "HEAT", "DRY", "FAN", "AUTO"}
    ALLOWED_FAN = {"AUTO", "LOW", "MEDIUM", "HIGH"}
    ALLOWED_SWING = {"ON", "OFF"}

    def __init__(self, repo, command_service):
        self.repo = repo
        self.command_service = command_service

    async def execute(
        self,
        store_id: str,
        request,
        admin: DashboardAdminSession,
    ) -> DashboardManualControlResult:
        target = self.repo.get_dashboard_manual_control_target(store_id, request.aircon_id)
        if target is None:
            raise AppException(DashboardErrorCode.DASHBOARD_AIRCON_NOT_FOUND)

        payload = self._build_ir_send_payload(request)
        records = self.repo.create_dashboard_manual_control_records(
            store_id,
            request.aircon_id,
            admin.member_id,
            payload,
        )

        logger.info(
            "수동 제어 접수",
            extra={"_obs": {
                "event": "manual_control",
                "log_group": "control",
                "payload": {
                    "admin_id": str(admin.member_id),
                    "store_id": str(store_id),
                    "aircon_id": str(request.aircon_id),
                    "control_request_id": str(records.control_request_id),
                    "power": request.power,
                    "target_temp_c": request.target_temp_c,
                },
            }},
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
            logger.exception(
                "manual control publish failed: store=%s aircon=%s command=%s",
                store_id, request.aircon_id, records.command_id,
            )
            self.repo.mark_dashboard_device_command_failed(records.command_id, PUBLISH_FAILED_REASON)
            return DashboardManualControlResult(
                control_request_id=records.control_request_id,
                command_id=records.command_id,
                status="FAILED",
            )

        self.repo.mark_dashboard_device_command_sent(records.command_id, command.cmd_id)
        return DashboardManualControlResult(
            control_request_id=records.control_request_id,
            command_id=records.command_id,
            status="PENDING",
        )

    @staticmethod
    def _build_ir_send_payload(request) -> dict:
        if request.power not in ManualControlUsecase.ALLOWED_POWER:
            raise AppException(DashboardErrorCode.DASHBOARD_INVALID_CONTROL_PAYLOAD)
        if request.mode is not None and request.mode not in ManualControlUsecase.ALLOWED_MODES:
            raise AppException(DashboardErrorCode.DASHBOARD_INVALID_CONTROL_PAYLOAD)
        if request.target_temp_c is not None and not 0 < request.target_temp_c < 40:
            raise AppException(DashboardErrorCode.DASHBOARD_INVALID_CONTROL_PAYLOAD)
        if request.fan is not None and request.fan not in ManualControlUsecase.ALLOWED_FAN:
            raise AppException(DashboardErrorCode.DASHBOARD_INVALID_CONTROL_PAYLOAD)
        if request.swing is not None and request.swing not in ManualControlUsecase.ALLOWED_SWING:
            raise AppException(DashboardErrorCode.DASHBOARD_INVALID_CONTROL_PAYLOAD)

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
