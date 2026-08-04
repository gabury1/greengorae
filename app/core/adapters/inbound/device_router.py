"""디바이스(허브/노드) 제어 HTTP 인바운드 어댑터.

NOTE **여덟 중 여섯은 부르는 데가 없고, 둘은 화면이 살아 있다**(2026-08-04 전수).
"프로덕션 호출 0건" 은 여덟 다 같지만 **뜻이 다르다** — 그 하나로 뭉뚱그리면 살아 있는
기능을 죽은 것으로 오해한다.

    살아 있다   set-interval · set-protocol
                대시보드 `/stores/{id}/devices` 에 패널이 마운트돼 있고
                Next 프록시 route 도 있다(`app/api/devices/…`). 최근 안 눌렸을 뿐이다.

    부르는 데 없다   command · status · commands(조회) · test · nodes/{mac}/reset · reset
                대시보드에 호출 코드도, 브라우저가 지나갈 프록시 route 도 없다.

재는 축 셋을 함께 봐야 한다 — ① 대시보드에 호출 코드가 있나 ② 브라우저가 도달할 프록시
route 가 있나 ③ 프로덕션 로그에 흔적이 있나. ③만 보면 "화면은 있는데 요즘 안 쓴 것"과
"길 자체가 없는 것"이 같아 보인다.

프로덕션 로그 실측: 최근 11일 189,568줄에서 `/devices/*` **0건**(404 조차 없다).
같은 로그에서 대시보드 축은 1368건까지 잡히므로 부재가 증거다.

그래서 **고치는 대신 닫아만 뒀다** — 자격과 감사는 세웠고, 소속 검증·Result·MAC 값객체는
백로그 J 로 미뤘다.

⚠️ 대시보드가 **여기 없는 라우트를 하나 부른다** — `GET /devices/protocols`. 그쪽엔 프록시
route 까지 있는데 서버에 짝이 없어 항상 404 로 떨어지고, 대시보드는 프로토콜 목록을 손으로
베낀 폴백으로 버틴다. **지원 프로토콜이 서버에서 화면으로 갈 길이 없다는 뜻이다**(백로그 L).
위 여섯과 성격이 다르다 — 저건 안 밟히는 길이고 이건 없는 길이다.

다시 재는 법:
    ssh -i ~/.claude/skills/tm-db/tempio-deploy.pem ubuntu@15.164.32.197 \\
      'docker logs --since 264h tempio-server 2>&1 | grep -c devices'
    grep -rn "devices/" --include=*.ts --include=*.tsx ~/work/soma/seo-nul/code/greengorae-dashboard/src ~/work/soma/seo-nul/code/greengorae-dashboard/app | grep -v node_modules
"""

from fastapi import APIRouter, Depends, Security

from app.common.dependencies import (
    get_command_service,
    get_dashboard_admin_session,
    get_hub_status_usecase,
    get_reset_hub_usecase,
    get_reset_node_usecase,
    get_set_interval_usecase,
    get_set_protocol_usecase,
    get_test_usecase,
)
from app.common.response import success
from app.core.adapters.inbound.dto.device_request import SetIntervalRequest, SetProtocolRequest
from app.core.application import HubStatusUsecase, TestUsecase
from app.core.application.device import (
    ResetHubUsecase,
    ResetNodeUsecase,
    SetIntervalUsecase,
    SetProtocolUsecase,
)
from app.core.domain.services import CommandService
from app.core.ports.external.dashboard_auth import DashboardSession

device_router = APIRouter(prefix="/devices", tags=["devices"])


# NOTE **자격은 대시보드 관리자 세션이다**(2026-08-04). 전에는 전역 `X-API-Key` 하나로
# 막았는데 그 키에는 **누가 눌렀는지가 없다** — 허브·노드 리셋처럼 되돌릴 수 없는 동작에
# 감사가 없다는 뜻이다. 이 경로의 유일한 호출자가 대시보드인 것은 실측으로 확인했다
# (펌웨어 소스에 `/devices` 문자열 0건, 허브는 MQTT 로만 말한다). 프론트는 이미 모든
# 요청에 Bearer 를 싣고 있어(`tempioFetch`) 서버만 옮기면 된다.
#
# `Security(...)` 를 쓰는 이유는 `dashboard_router` 와 같다 — OpenAPI 에 보안 요구가
# 선언되어 Swagger 에 자물쇠가 붙는다. 재는 그물: `tests/unit/test_device_router_auth_gate.py`.
@device_router.post("/hubs/{hub_id}/command")
async def send_command(
    hub_id: str,
    commands: list,
    _admin: DashboardSession = Security(get_dashboard_admin_session),
    command_service: CommandService = Depends(get_command_service),
):
    # hub_id는 UUID·MAC 둘 다 허용 — 발행용 MAC 해석은 send_command가 소유한다.
    # (한때 이 엔드포인트만 해석을 안 태워 UUID로 부르면 명령이 조용히 유실됐다.)
    await command_service.send_command(hub_id, commands)
    return success()


@device_router.post("/hubs/{hub_id}/status")
async def request_hub_status(
    hub_id: str,
    admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: HubStatusUsecase = Depends(get_hub_status_usecase),
):
    await usecase.execute(admin, hub_id)
    return success()


@device_router.get("/hubs/{hub_id}/commands")
def command_history(
    hub_id: str,
    limit: int = 50,  # 조회 상한 기본값. 무한 로그 반환을 막는 안전 페이지 크기.
    _admin: DashboardSession = Security(get_dashboard_admin_session),
    command_service: CommandService = Depends(get_command_service),
):
    # 이 조회에는 전에 게이트가 **아예 없었다**(쓰기 쪽은 선택적 API 키라도 있었다).
    # 어느 허브에 무슨 명령이 오갔는지는 그 자체로 운영 정보라 같은 자격으로 닫는다.
    return success(command_service.get_command_logs(hub_id, limit))


@device_router.post("/hubs/{hub_id}/test")
async def send_test(
    hub_id: str,
    target: str,
    led: bool = False,  # LED 점멸 동반 여부(현장에서 어느 노드가 반응하는지 눈으로 확인용).
    admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: TestUsecase = Depends(get_test_usecase),
):
    cmd = await usecase.execute(admin, hub_id, target, led)
    # 발행된 명령 식별자(cmd_id)를 에코백해 호출자가 이후 결과를 추적할 수 있게 한다.
    return success({"cmd_id": cmd.cmd_id, "target": target, "led": led})


@device_router.post("/hubs/{hub_id}/nodes/{mac_address}/set-protocol")
async def set_protocol(
    hub_id: str,
    mac_address: str,
    req: SetProtocolRequest,
    admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: SetProtocolUsecase = Depends(get_set_protocol_usecase),
):
    result = await usecase.execute(admin, hub_id, mac_address, req.protocol)
    return success(result)


@device_router.post("/hubs/{hub_id}/nodes/{mac_address}/set-interval")
async def set_interval(
    hub_id: str,
    mac_address: str,
    req: SetIntervalRequest,
    admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: SetIntervalUsecase = Depends(get_set_interval_usecase),
):
    result = await usecase.execute(admin, hub_id, mac_address, req.interval_sec)
    return success(result)


@device_router.post("/hubs/{hub_id}/nodes/{mac_address}/reset")
async def reset_node(
    hub_id: str,
    mac_address: str,
    admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: ResetNodeUsecase = Depends(get_reset_node_usecase),
):
    result = await usecase.execute(admin, hub_id, mac_address)
    return success(result)


@device_router.post("/hubs/{hub_id}/reset")
async def reset_hub(
    hub_id: str,
    admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: ResetHubUsecase = Depends(get_reset_hub_usecase),
):
    result = await usecase.execute(admin, hub_id)
    return success(result)
