"""지원 프로토콜 목록이 서버에서 화면으로 가는 길을 재는 그물.

왜 필요한가: 대시보드는 `GET /devices/protocols` 를 **이미 부르고 있었다**(Next 프록시
      route 까지 갖춰 놓고). 그런데 서버에 짝이 없어 항상 404 로 떨어졌고, 그래서 화면은
      프로토콜 목록을 **손으로 베낀 폴백**으로 버텼다. 그 레포 커밋이 자백한다 —
      *"SET_PROTOCOL 폴백에 LG2 복귀 (서버 e5b7b06서 지원 추가됨)"*. 어휘 두 벌을 사람이
      맞추고 있었다는 뜻이다.

무엇을 재나 — **정본과 응답이 같은 것**. 목록을 여기서 다시 적으면 벌이 셋이 된다.
"""

from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.common.dependencies import get_dashboard_admin_session
from app.common.error.error_handler import register_error_handlers
from app.core.adapters.inbound.api_v1_router import api_v1_router
from app.core.application.auth import ResolveDashboardSessionUsecase
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.domain.models.device.enums.aircon_protocol import AirconProtocol

PATH = "/api/v1/devices/protocols"
SESSION = DashboardSession(member_id="admin-1", email="a@example.com", is_platform_admin=True)


def build_client(*, session: DashboardSession | None = None) -> TestClient:
    app = FastAPI()
    app.include_router(api_v1_router)
    register_error_handlers(app)
    app.state.container = SimpleNamespace(
        api_key="",
        resolve_dashboard_session_usecase=ResolveDashboardSessionUsecase(
            token_verifier=None, admin_repository=None
        ),
    )
    if session is not None:
        app.dependency_overrides[get_dashboard_admin_session] = lambda: session
    return TestClient(app, raise_server_exceptions=False)


def test_지원_목록을_돌려준다():
    response = build_client(session=SESSION).get(PATH)

    assert response.status_code == 200, response.text[:200]
    assert response.json()["data"] == [p.value for p in AirconProtocol]


def test_정본에_멤버가_늘면_응답도_늘어난다():
    """목록을 라우터가 따로 들지 않는다는 것을 잰다.

    응답을 손으로 나열하면 `AirconProtocol` 에 하나를 더할 때 여기가 안 따라오고,
    **그러면 화면이 여전히 못 고르는 프로토콜**이 생긴다. 지금 고친 병이 그것이다.
    """
    data = build_client(session=SESSION).get(PATH).json()["data"]

    assert len(data) == len(AirconProtocol)
    assert set(data) == {p.value for p in AirconProtocol}


def test_이름만_나간다():
    """`decode_type` 은 펌웨어와의 약속이라 화면에 나갈 이유가 없다.

    대시보드는 `string[]` 로 받는다(`tempioFetch<string[]>`) — 모양이 곧 계약이다.
    """
    data = build_client(session=SESSION).get(PATH).json()["data"]

    assert all(isinstance(item, str) for item in data)


def test_자격_없으면_안_준다():
    # 같은 라우터의 나머지와 같은 문을 쓴다. 지원 목록도 운영 정보다.
    response = build_client().get(PATH)

    assert (response.json() or {}).get("code", "").startswith("DASHBOARD_")
