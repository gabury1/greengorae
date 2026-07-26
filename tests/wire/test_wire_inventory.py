"""wire 스냅샷 커버리지 가드.

`tests/wire/`의 나머지 파일들이 아래 64개 엔드포인트를 **전부** 박제하고 있다
(2026-07-26 계측 확인: 64/64). 이 테스트는 그 사실을 유지시키는 래칫이다 —
라우터에 엔드포인트를 추가·삭제·경로변경 하면 여기서 먼저 빨개지고, 그때
`tests/wire/test_wire_<도메인>.py`에 스냅샷을 같이 추가하라는 신호가 된다.

경로 목록만 검사한다(응답 본문은 각 test_wire_* 파일의 스냅샷이 본다).
"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.routing import APIRoute

from app.core.adapters.inbound.api_v1_router import api_v1_router

# 스냅샷이 덮고 있는 wire 표면 전체. 정렬 상태 유지.
EXPECTED_ROUTES = [
    "DELETE /api/v1/dashboard/stores/{store_id}/aircons/{aircon_id}",
    "DELETE /api/v1/dashboard/stores/{store_id}/aircons/{aircon_id}/nodes/{node_id}",
    "DELETE /api/v1/dashboard/stores/{store_id}/control/overrides/{override_id}",
    "DELETE /api/v1/dashboard/stores/{store_id}/hubs/{hub_id}",
    "DELETE /api/v1/dashboard/stores/{store_id}/invitations",
    "DELETE /api/v1/dashboard/users/{member_id}",
    "DELETE /api/v1/dashboard/users/{member_id}/memberships/{membership_id}",
    "GET /api/v1/auth/me",
    "GET /api/v1/dashboard/hubs/unregistered",
    "GET /api/v1/dashboard/stores",
    "GET /api/v1/dashboard/stores/{store_id}",
    "GET /api/v1/dashboard/stores/{store_id}/aircons",
    "GET /api/v1/dashboard/stores/{store_id}/aircons/{aircon_id}",
    "GET /api/v1/dashboard/stores/{store_id}/commands",
    "GET /api/v1/dashboard/stores/{store_id}/control",
    "GET /api/v1/dashboard/stores/{store_id}/control/overrides",
    "GET /api/v1/dashboard/stores/{store_id}/hubs",
    "GET /api/v1/dashboard/stores/{store_id}/hubs/{hub_id}",
    "GET /api/v1/dashboard/stores/{store_id}/nodes/unassigned",
    "GET /api/v1/dashboard/stores/{store_id}/readings",
    "GET /api/v1/dashboard/stores/{store_id}/savings-estimate",
    "GET /api/v1/dashboard/stores/{store_id}/schedule",
    "GET /api/v1/dashboard/users",
    "GET /api/v1/dashboard/users/{member_id}",
    "GET /api/v1/dashboard/users/{member_id}/memberships",
    "GET /api/v1/dashboard/work-orders",
    "GET /api/v1/dashboard/work-orders/{work_order_id}",
    "GET /api/v1/devices/hubs/{hub_id}/commands",
    "GET /api/v1/devices/reports",
    "GET /api/v1/mobile/home",
    "GET /api/v1/mobile/recent-events",
    "GET /api/v1/mobile/settings",
    "PATCH /api/v1/dashboard/stores/{store_id}/aircons/{aircon_id}",
    "PATCH /api/v1/dashboard/stores/{store_id}/aircons/{aircon_id}/nodes",
    "PATCH /api/v1/dashboard/users/{member_id}",
    "PATCH /api/v1/dashboard/users/{member_id}/memberships/{membership_id}",
    "POST /api/v1/auth/dev-token",
    "POST /api/v1/auth/join-store",
    "POST /api/v1/auth/logout",
    "POST /api/v1/auth/refresh",
    "POST /api/v1/auth/social-login",
    "POST /api/v1/dashboard/stores",
    "POST /api/v1/dashboard/stores/{store_id}/aircons",
    "POST /api/v1/dashboard/stores/{store_id}/commands",
    "POST /api/v1/dashboard/stores/{store_id}/control/overrides",
    "POST /api/v1/dashboard/stores/{store_id}/hubs",
    "POST /api/v1/dashboard/stores/{store_id}/invitations",
    "POST /api/v1/dashboard/stores/{store_id}/work-orders",
    "POST /api/v1/dashboard/users",
    "POST /api/v1/dashboard/users/{member_id}/memberships",
    "POST /api/v1/dashboard/work-orders/{work_order_id}/cancel",
    "POST /api/v1/dashboard/work-orders/{work_order_id}/complete",
    "POST /api/v1/devices/hubs/{hub_id}/command",
    "POST /api/v1/devices/hubs/{hub_id}/nodes/{mac_address}/reset",
    "POST /api/v1/devices/hubs/{hub_id}/nodes/{mac_address}/set-interval",
    "POST /api/v1/devices/hubs/{hub_id}/nodes/{mac_address}/set-protocol",
    "POST /api/v1/devices/hubs/{hub_id}/reset",
    "POST /api/v1/devices/hubs/{hub_id}/status",
    "POST /api/v1/devices/hubs/{hub_id}/test",
    "POST /api/v1/mobile/feedback",
    "PUT /api/v1/dashboard/stores/{store_id}/owner",
    "PUT /api/v1/dashboard/stores/{store_id}/schedule",
    "PUT /api/v1/mobile/settings/business-hours",
    "PUT /api/v1/mobile/settings/temperature-range",
]


def _actual_routes() -> list[str]:
    app = FastAPI()
    app.include_router(api_v1_router)
    return sorted(
        f"{method} {route.path}"
        for route in app.routes
        if isinstance(route, APIRoute)
        for method in route.methods
    )


def test_wire_snapshots_cover_every_api_v1_route():
    actual = _actual_routes()
    added = sorted(set(actual) - set(EXPECTED_ROUTES))
    removed = sorted(set(EXPECTED_ROUTES) - set(actual))

    assert not added, (
        "wire 스냅샷 없는 새 엔드포인트: "
        + ", ".join(added)
        + " — tests/wire/test_wire_<도메인>.py에 스냅샷을 추가하고 이 목록을 갱신하라."
    )
    assert not removed, "사라진 엔드포인트: " + ", ".join(removed) + " — 스냅샷과 이 목록을 함께 지워라."


def test_wire_route_count_is_64():
    # 목록 갱신을 잊고 개수만 바뀌는 경우를 위한 이중 확인.
    assert len(_actual_routes()) == 64
