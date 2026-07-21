# ══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case   [폴더: application/control]
# 왜 이 레이어인가: 대시보드 "수동 에어컨 제어" 한 유스케이스를 조율한다.
#   repo(영속성 포트)로 대상 조회·명령 레코드 생성/상태갱신을 하고, command_service(발행 포트)로
#   허브에 IR 명령을 내보낸다. 자기 소유의 사업규칙은 없고(페이로드 값 검증은 도메인 Command 계약을
#   경유), driving 어댑터(HTTP 라우터)와 도메인/포트 사이에서 순서·트랜잭션 흐름만 엮는다.
# 의존 규칙: application → (ports, domain, common)만. 어댑터·fastapi·sqlalchemy 직접 import 금지.
# 경계 점검: ✅ import가 common.error / domain.models / ports.dashboard_auth / ports.models 뿐이다.
#   repo·command_service는 생성자로 주입받는 추상(포트)이라 구체 어댑터를 직접 참조하지 않는다.
#   Command·DashboardManualControlResult는 도메인 모델, DashboardAdminSession은 포트 타입 — 화살표가
#   모두 안쪽을 향한다.
# ═══════════════════════════════════════════════════════
"""수동 에어컨 제어 유스케이스.

목적: 관리자가 대시보드에서 특정 에어컨에 IR 명령(전원/모드/온도/풍량/스윙)을 직접 내릴 때
그 요청을 받아 검증→기록→허브 발행→상태확정까지 하나의 흐름으로 처리한다.

핵심 책임:
- 대상 에어컨 존재 확인, 명령 레코드 생성, 발행 성공/실패에 따른 command 상태 마킹.
- 발행 실패를 삼켜 FE에 안전한 사유(PUBLISH_FAILED_REASON)로 남기고 FAILED로 응답.

주요 협력자:
- repo(영속성 포트): 대상 조회 / 명령 레코드 생성 / SENT·FAILED 마킹.
- command_service(발행 포트): 허브로 Command 리스트 전송.
- 도메인: Command(IR 페이로드 계약·빌더), DashboardManualControlResult(결과 값객체).
- 포트: DashboardAdminSession(인증된 관리자 신원).
"""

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
        # 존재 확인이 먼저 — 없는 에어컨이면 레코드도 발행도 시작하지 않고 즉시 404성 에러
        target = self.repo.get_dashboard_manual_control_target(store_id, request.aircon_id)
        if target is None:
            raise AppException(DashboardErrorCode.DASHBOARD_AIRCON_NOT_FOUND)

        # 페이로드 확정 후 레코드 생성 — 발행 전에 먼저 기록해 "접수됨" 상태를 남긴다(발행 실패 추적 가능)
        payload = self._build_ir_send_payload(request)
        records = self.repo.create_dashboard_manual_control_records(
            store_id,
            request.aircon_id,
            admin.member_id,
            payload,
        )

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
                        "control_request_id": str(records.control_request_id),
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
                records.command_id,
            )
            self.repo.mark_dashboard_device_command_failed(records.command_id, PUBLISH_FAILED_REASON)
            return DashboardManualControlResult(
                control_request_id=records.control_request_id,
                command_id=records.command_id,
                status="FAILED",
            )

        # 발행 성공 = "보냈다"까지만 보장 — 허브 실제 반영은 비동기라 여기선 PENDING으로 남긴다
        self.repo.mark_dashboard_device_command_sent(records.command_id, command.cmd_id)
        return DashboardManualControlResult(
            control_request_id=records.control_request_id,
            command_id=records.command_id,
            status="PENDING",
        )

    @staticmethod
    def _build_ir_send_payload(request) -> dict:
        # 화이트리스트 검증 — 허용 집합 밖 값/범위 이탈은 발행 전에 일괄 INVALID로 차단
        if request.power not in ManualControlUsecase.ALLOWED_POWER:
            raise AppException(DashboardErrorCode.DASHBOARD_INVALID_CONTROL_PAYLOAD)
        if request.mode is not None and request.mode not in ManualControlUsecase.ALLOWED_MODES:
            raise AppException(DashboardErrorCode.DASHBOARD_INVALID_CONTROL_PAYLOAD)
        # 0<temp<40: 섭씨 상식 범위 밖(0·40 포함)은 오입력으로 간주해 배제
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
