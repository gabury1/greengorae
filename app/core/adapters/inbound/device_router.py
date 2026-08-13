"""디바이스(허브/노드) 제어 HTTP 인바운드 어댑터.

NOTE **여섯은 부르는 데가 없고, 셋은 화면이 쓴다**(2026-08-04 전수).
"프로덕션 호출 0건" 은 다 같지만 **뜻이 다르다** — 그 하나로 뭉뚱그리면 살아 있는
기능을 죽은 것으로 오해한다.

    화면이 쓴다  set-interval · set-protocol · protocols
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

NOTE `GET /protocols` 가 화면 드롭다운의 정본 출처다(백로그 L) — 배경은 그 핸들러의
docstring 참고.

다시 재는 법 — 위 두 실측은 **레포 밖**이라 손으로 잰다(CI 에서 돌지 않는다):
    ssh -i ~/.claude/skills/tm-db/tempio-deploy.pem ubuntu@15.164.32.197 \\
      'docker logs --since 264h tempio-server 2>&1 | grep -c devices'
    대시보드 레포(`greengorae-dashboard`)의 `src`·`app` 에서 "devices/" 를 .ts/.tsx 로
    grep 한다 — node_modules 는 뺀다.

레포 **안**에서 다시 잴 수 있는 것은 "이 판정에 몇 곳이 매달려 있나" 다. 아래가 이 docstring 을
정본으로 가리키는 자리 전부이므로, 판정이 바뀌면 같이 고쳐야 할 목록이기도 하다:
    grep -rn "device_router" app --include=*.py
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
from app.core.domain.models.device.enums.aircon_protocol import AirconProtocol
from app.core.domain.services import CommandService
from app.core.ports.external.dashboard_auth import DashboardSession

device_router = APIRouter(prefix="/devices", tags=["devices"])


# NOTE **자격은 대시보드 관리자 세션이다.** 되돌릴 수 없는 동작(허브·노드 리셋)에는
# 누가 눌렀는지가 남아야 하는데, 전역 API 키 한 개로는 그 식별이 안 된다. 이 경로의
# 유일한 호출자가 대시보드인 것은 실측으로 확인했다(펌웨어 소스에 `/devices` 문자열
# 0건, 허브는 MQTT 로만 말한다). 프론트는 이미 모든 요청에 Bearer 를 싣는다(`tempioFetch`).
#
# `Security(...)` 를 쓰는 이유는 `dashboard_router` 와 같다 — OpenAPI 에 보안 요구가
# 선언되어 Swagger 에 자물쇠가 붙는다. 재는 그물: `tests/unit/test_device_router_auth_gate.py`.
@device_router.get("/protocols")
def supported_protocols(
    _admin: DashboardSession = Security(get_dashboard_admin_session),
):
    """허브가 알아듣는 IR 프로토콜 이름 목록.

    화면의 SET_PROTOCOL 드롭다운이 이걸 소스로 쓴다. **정본에서 바로 낸다** —
    여기서 목록을 다시 나열하면 `AirconProtocol` 에 하나를 더할 때 이 자리가 안 따라오고,
    그러면 서버는 지원하는데 화면에서는 고를 수 없는 프로토콜이 생긴다(백로그 L).

    `decode_type` 은 싣지 않는다 — 펌웨어(`handleSetProtocol`)와의 약속이지 화면이 알
    값이 아니다. 대시보드는 `string[]` 로 받는다.
    """
    # 선언 순서가 곧 드롭다운 순서다.
    return success([protocol.value for protocol in AirconProtocol])


@device_router.post("/hubs/{hub_id}/command")
async def send_command(
    hub_id: str,
    commands: list,
    _admin: DashboardSession = Security(get_dashboard_admin_session),
    command_service: CommandService = Depends(get_command_service),
):
    # hub_id는 UUID·MAC 둘 다 허용 — 발행용 MAC 해석은 send_command가 소유한다.
    # (이 해석을 건너뛰면 UUID로 부른 요청의 명령이 조용히 유실된다.)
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
    # 어느 허브에 무슨 명령이 오갔는지는 그 자체로 운영 정보라, 쓰기 경로와 같은
    # 자격(대시보드 관리자 세션)으로 닫는다.
    return success(command_service.get_command_logs(hub_id, limit))


@device_router.post("/hubs/{hub_id}/test")
async def send_test(
    hub_id: str,
    target: str,
    led: bool = False,  # LED 점멸 동반 여부(현장에서 어느 노드가 반응하는지 눈으로 확인용).
    admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: TestUsecase = Depends(get_test_usecase),
):
    # 에코백 세 키는 유즈케이스가 조립한다 — 라우터는 반환을 그대로 통과시킨다(규율 §3).
    return success(await usecase.execute(admin, hub_id, target, led))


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
