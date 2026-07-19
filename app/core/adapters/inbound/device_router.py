#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Adapters · Inbound(driving)   [폴더: adapters/inbound]
# 왜 이 레이어인가: FastAPI APIRouter로 HTTP 엔드포인트를 노출하고, 경로/쿼리/바디를
#   Depends로 주입받은 Usecase·Service 호출로 번역만 한다. 자기 비즈니스 규칙이 전혀 없고
#   결과를 success()로 포장해 돌려줄 뿐 — 전형적인 "바깥→안"으로 들어오는 문(driving adapter).
# 의존 규칙: adapters → application → domain (안쪽만 import 가능). fastapi/DTO 등 프레임워크
#   의존은 이 바깥 레이어에서만 허용. 반대로 application/domain이 이 파일을 import하면 안 됨.
# 경계 점검: ✅ 화살표 방향은 모두 안쪽/동일레이어(fastapi=자기 인프라, application 유스케이스,
#   같은 inbound의 dto, domain.services)로 위반 없음. domain이나 outbound 구현을 역참조하지 않음.
#   [주의(위반 아님)] line24·34·53의 report_history/send_command/command_history는 application
#   유스케이스를 거치지 않고 domain.services(CommandService/ReportService)를 직접 호출한다.
#   방향은 여전히 안쪽이라 규칙 위반은 아니지만, application 조율 계층을 건너뛴 지름길이라
#   조율 로직이 늘어나면 유스케이스로 승격하는 편이 일관적이다.
#═══════════════════════════════════════════════════════
"""디바이스(허브/노드) 제어 HTTP 인바운드 어댑터.

목적: 그린고래 매장 에어컨 허브·노드에 대한 명령/상태/리셋/설정 REST 엔드포인트 제공.
핵심 책임: HTTP 요청을 파싱해 알맞은 애플리케이션 유스케이스 또는 도메인 서비스로 위임하고,
  공통 응답 포맷(success)으로 감싼다. 인증이 필요한 쓰기 계열은 라우터 데코레이터 레벨에서
  api_key_verifier 의존성으로 방어한다.
주요 협력자:
  - Application: HubStatusUsecase, TestUsecase, ResetHubUsecase, ResetNodeUsecase,
    SetIntervalUsecase, SetProtocolUsecase (조율이 필요한 유스케이스)
  - Domain services: CommandService, ReportService (조회/명령 로그 등 단순 위임)
  - Common: dependencies(DI 배선), response(success), inbound DTO(SetIntervalRequest 등)
"""
from fastapi import APIRouter, Depends

from app.common.dependencies import (
    get_api_key_verifier,
    get_command_service,
    get_hub_status_usecase,
    get_report_service,
    get_reset_hub_usecase,
    get_reset_node_usecase,
    get_set_interval_usecase,
    get_set_protocol_usecase,
    get_test_usecase,
)
from app.common.response import success
from app.core.adapters.inbound.dto.device_request import SetIntervalRequest, SetProtocolRequest
from app.core.application import HubStatusUsecase, TestUsecase
from app.core.application.device import ResetHubUsecase, ResetNodeUsecase, SetIntervalUsecase, SetProtocolUsecase
from app.core.domain.services import CommandService, ReportService

device_router = APIRouter(prefix="/devices", tags=["devices"])


@device_router.get("/reports")
def report_history(report_svc: ReportService = Depends(get_report_service)):
    return success(report_svc.get_history())


# 쓰기 계열 엔드포인트: dependencies=[Depends(get_api_key_verifier)]로 라우트 진입 전 인증.
# 반환값을 안 쓰는 순수 사이드이펙트 의존성이라 함수 인자가 아닌 데코레이터 레벨에 건다.
@device_router.post("/hubs/{hub_id}/command", dependencies=[Depends(get_api_key_verifier)])
async def send_command(
    hub_id: str,
    commands: list,
    command_svc: CommandService = Depends(get_command_service),
):
    await command_svc.send_command(hub_id, commands)
    return success()


@device_router.post("/hubs/{hub_id}/status", dependencies=[Depends(get_api_key_verifier)])
async def request_hub_status(
    hub_id: str,
    usecase: HubStatusUsecase = Depends(get_hub_status_usecase),
):
    await usecase.execute(hub_id)
    return success()


@device_router.get("/hubs/{hub_id}/commands")
def command_history(
    hub_id: str,
    limit: int = 50,  # 조회 상한 기본값. 무한 로그 반환을 막는 안전 페이지 크기.
    command_svc: CommandService = Depends(get_command_service),
):
    return success(command_svc.get_command_logs(hub_id, limit))


@device_router.post("/hubs/{hub_id}/test", dependencies=[Depends(get_api_key_verifier)])
async def send_test(
    hub_id: str,
    target: str,
    led: bool = False,  # LED 점멸 동반 여부(현장에서 어느 노드가 반응하는지 눈으로 확인용).
    usecase: TestUsecase = Depends(get_test_usecase),
):
    cmd = await usecase.execute(hub_id, target, led)
    # 발행된 명령 식별자(cmd_id)를 에코백해 호출자가 이후 결과를 추적할 수 있게 한다.
    return success({"cmd_id": cmd.cmd_id, "target": target, "led": led})


@device_router.post("/hubs/{hub_id}/nodes/{mac_address}/set-protocol", dependencies=[Depends(get_api_key_verifier)])
async def set_protocol(hub_id: str, mac_address: str, req: SetProtocolRequest, usecase: SetProtocolUsecase = Depends(get_set_protocol_usecase)):
    result = await usecase.execute(hub_id, mac_address, req.protocol)
    return success(result)


@device_router.post("/hubs/{hub_id}/nodes/{mac_address}/set-interval", dependencies=[Depends(get_api_key_verifier)])
async def set_interval(hub_id: str, mac_address: str, req: SetIntervalRequest, usecase: SetIntervalUsecase = Depends(get_set_interval_usecase)):
    result = await usecase.execute(hub_id, mac_address, req.interval_sec)
    return success(result)


@device_router.post("/hubs/{hub_id}/nodes/{mac_address}/reset", dependencies=[Depends(get_api_key_verifier)])
async def reset_node(hub_id: str, mac_address: str, usecase: ResetNodeUsecase = Depends(get_reset_node_usecase)):
    result = await usecase.execute(hub_id, mac_address)
    return success(result)


@device_router.post("/hubs/{hub_id}/reset", dependencies=[Depends(get_api_key_verifier)])
async def reset_hub(hub_id: str, usecase: ResetHubUsecase = Depends(get_reset_hub_usecase)):
    result = await usecase.execute(hub_id)
    return success(result)
