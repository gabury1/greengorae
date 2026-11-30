"""wire 스냅샷 커버리지 가드.

`tests/wire/`의 나머지 파일들이 아래 83개 엔드포인트를 **전부** 박제하고 있다.
이 테스트는 그 사실을 유지시키는 래칫이다 —
라우터에 엔드포인트를 추가·삭제·경로변경 하면 여기서 먼저 빨개지고, 그때
`tests/wire/test_wire_<도메인>.py`에 스냅샷을 같이 추가하라는 신호가 된다.

경로 목록만 검사한다(응답 본문은 각 test_wire_* 파일의 스냅샷이 본다).

개수가 바뀔 때마다 까닭을 한 줄 남긴다 — 그 줄이 없으면 나중에 충돌을 풀 때
"N 다음이 왜 N+2 인가"를 이력만으로 복원하지 못한다.

NOTE 2026-07-27 64 → 61: control/overrides 3종을 「사용처 0 경로 정리」 작업 R로 철거했다.
NOTE 2026-09-15 78 → 80: 점주 앱 시간표 창구 둘(`GET`·`PATCH /mobile/zones/{zone_id}/schedule`)을
    열었다(1C-M2-S §A). 61 과 78 사이는 이 파일에 기록이 없다.
NOTE 2026-09-15 81 → 82: 통계 탭 실측 시계열(`GET /mobile/zones/{zone_id}/readings`)을
    열었다(§C-뒤 C5). 온도와 습도가 한 창구다 — 갈라 두면 칩 전환마다 왕복이 생긴다.
NOTE 2026-09-15 82 → 83: 통계 탭 설정 이력(`GET /mobile/zones/{zone_id}/setpoint-history`)을
    열었다(§C-뒤 C6). 실측과 창구를 가른 것은 모양이 달라서다 — 균일한 표본 배열이 아니라
    불규칙한 전환점 목록이고, 넓은 창에서는 아예 안 그린다.
"""

from __future__ import annotations

import re
from pathlib import Path

from fastapi import FastAPI
from fastapi.routing import APIRoute

from app.core.adapters.inbound.api_v1_router import api_v1_router

# 스냅샷이 덮고 있는 wire 표면 전체. 정렬 상태 유지.
EXPECTED_ROUTES = [
    "DELETE /api/v1/dashboard/stores/{store_id}/aircons/{aircon_id}",
    "DELETE /api/v1/dashboard/stores/{store_id}/aircons/{aircon_id}/nodes/{node_id}",
    "DELETE /api/v1/dashboard/stores/{store_id}/hubs/{hub_id}",
    "DELETE /api/v1/dashboard/stores/{store_id}/hubs/{hub_id}/nodes/{node_id}",
    "DELETE /api/v1/dashboard/stores/{store_id}/invitations",
    "DELETE /api/v1/dashboard/stores/{store_id}/zones/{zone_id}",
    "DELETE /api/v1/dashboard/stores/{store_id}/zones/{zone_id}/aircons/{aircon_id}",
    "DELETE /api/v1/dashboard/devices/{mac}",
    "DELETE /api/v1/dashboard/devices/{mac}/retire",
    "DELETE /api/v1/dashboard/users/{member_id}",
    "DELETE /api/v1/dashboard/users/{member_id}/memberships/{membership_id}",
    "GET /api/v1/auth/me",
    "GET /api/v1/dashboard/devices",
    "GET /api/v1/dashboard/hubs/unassigned",
    "GET /api/v1/dashboard/stores",
    "GET /api/v1/dashboard/stores/{store_id}",
    "GET /api/v1/dashboard/stores/{store_id}/aircons",
    "GET /api/v1/dashboard/stores/{store_id}/aircons/{aircon_id}",
    "GET /api/v1/dashboard/stores/{store_id}/commands",
    "GET /api/v1/dashboard/stores/{store_id}/control",
    "GET /api/v1/dashboard/stores/{store_id}/hubs",
    "GET /api/v1/dashboard/stores/{store_id}/hubs/{hub_id}",
    "GET /api/v1/dashboard/stores/{store_id}/hubs/{hub_id}/whitelist",
    "GET /api/v1/dashboard/stores/{store_id}/nodes/unassigned",
    "GET /api/v1/dashboard/stores/{store_id}/readings",
    "GET /api/v1/dashboard/stores/{store_id}/schedule-changes",
    "GET /api/v1/dashboard/stores/{store_id}/schedule",
    "GET /api/v1/dashboard/stores/{store_id}/zones",
    "GET /api/v1/dashboard/stores/{store_id}/zones/{zone_id}",
    "GET /api/v1/dashboard/stores/{store_id}/zones/{zone_id}/schedule",
    "GET /api/v1/dashboard/users",
    "GET /api/v1/dashboard/users/{member_id}",
    "GET /api/v1/dashboard/users/{member_id}/memberships",
    "GET /api/v1/dashboard/work-orders",
    "GET /api/v1/dashboard/work-orders/{work_order_id}",
    "GET /api/v1/devices/hubs/{hub_id}/commands",
    "GET /api/v1/devices/protocols",
    "GET /api/v1/health/ready",
    "GET /api/v1/mobile/home",
    "GET /api/v1/mobile/recent-events",
    "GET /api/v1/mobile/settings",
    "GET /api/v1/mobile/zones",
    "GET /api/v1/mobile/zones/{zone_id}/readings",
    "GET /api/v1/mobile/zones/{zone_id}/schedule",
    "GET /api/v1/mobile/zones/{zone_id}/setpoint-history",
    "PATCH /api/v1/dashboard/devices/{mac}",
    "PATCH /api/v1/dashboard/stores/{store_id}/aircons/{aircon_id}",
    "PATCH /api/v1/dashboard/stores/{store_id}/aircons/{aircon_id}/nodes",
    "PATCH /api/v1/dashboard/stores/{store_id}/zones/{zone_id}",
    "PATCH /api/v1/dashboard/stores/{store_id}/zones/{zone_id}/schedule",
    "PATCH /api/v1/dashboard/users/{member_id}",
    "PATCH /api/v1/dashboard/users/{member_id}/memberships/{membership_id}",
    "PATCH /api/v1/mobile/zones/{zone_id}/schedule",
    "POST /api/v1/auth/dev-token",
    "POST /api/v1/auth/join-store",
    "POST /api/v1/auth/logout",
    "POST /api/v1/auth/refresh",
    "POST /api/v1/auth/social-login",
    "POST /api/v1/dashboard/devices",
    "POST /api/v1/dashboard/devices/{mac}/retire",
    "POST /api/v1/dashboard/stores",
    "POST /api/v1/dashboard/stores/{store_id}/aircons",
    "POST /api/v1/dashboard/stores/{store_id}/commands",
    "POST /api/v1/dashboard/stores/{store_id}/hubs",
    "POST /api/v1/dashboard/stores/{store_id}/hubs/{hub_id}/nodes",
    "POST /api/v1/dashboard/stores/{store_id}/hubs/{hub_id}/whitelist/sync",
    "POST /api/v1/dashboard/stores/{store_id}/invitations",
    "POST /api/v1/dashboard/stores/{store_id}/work-orders",
    "POST /api/v1/dashboard/stores/{store_id}/zones",
    "POST /api/v1/dashboard/users",
    "POST /api/v1/dashboard/users/{member_id}/memberships",
    "POST /api/v1/dashboard/work-orders/{work_order_id}/cancel",
    "POST /api/v1/dashboard/work-orders/{work_order_id}/complete",
    "POST /api/v1/devices/hubs/{hub_id}/nodes/{mac_address}/reset",
    "POST /api/v1/devices/hubs/{hub_id}/nodes/{mac_address}/set-interval",
    "POST /api/v1/devices/hubs/{hub_id}/nodes/{mac_address}/set-protocol",
    "POST /api/v1/devices/hubs/{hub_id}/reset",
    "POST /api/v1/devices/hubs/{hub_id}/status",
    "POST /api/v1/devices/hubs/{hub_id}/test",
    "POST /api/v1/mobile/feedback",
    "POST /api/v1/mobile/feedback/{feedback_id}/expand",
    "POST /api/v1/mobile/zones/{zone_id}/operation-mode",
    "PUT /api/v1/dashboard/stores/{store_id}/owner",
    "PUT /api/v1/dashboard/stores/{store_id}/schedule",
    "PUT /api/v1/dashboard/stores/{store_id}/zones/{zone_id}/aircons/{aircon_id}",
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


def test_wire_route_count_is_83():
    # 목록 갱신을 잊고 개수만 바뀌는 경우를 위한 이중 확인.
    # 2026-08-03 60 → 59: `GET /devices/reports` 를 걷었다(소비자 0, 백로그 I).
    # 2026-08-04 59 → 60: `GET /devices/protocols` 를 냈다. 대시보드가 프록시 route 까지
    #   갖춰 놓고 부르는데 서버에 짝이 없어 늘 404 였다(백로그 L).
    # 2026-08-13 60 → 62: 기기 대장 창구 둘을 냈다(`POST`·`GET /dashboard/devices`).
    #   창고 물건이 서버에 기록이 없어 MAC 재고를 셀 수 없었다(TG-265).
    # 2026-08-13 62 → 66: 대장 창구 넷을 더 냈다(수정·삭제·폐기·되살림). 게이트를 켜기
    #   전에 잘못 등록한 것을 고칠 길이 있어야 한다(TG-265, 슬라이스 S5).
    # 2026-08-14 66 → 73: 존 창구 일곱을 냈다(CRUD 다섯 + 에어컨 배정/해제 둘). 제어 단위를
    #   에어컨 1대에서 공간으로 옮기는 첫 창구다(TG-265 1B, 슬라이스 S4).
    # 2026-08-17 73 → 73: **수가 안 바뀌고 한 자리가 갈렸다.** 전량 교체
    #   (`PATCH …/zones/{zone_id}/aircons`)를 닫고 한 대씩 붙이는
    #   `PUT …/zones/{zone_id}/aircons/{aircon_id}` 를 열었다 — 1:N 이라 전량 계약이 애초에
    #   맞지 않았다(TG-265). 개수만 보는 이 단언이 그런 교체를 못 잡는다는 것이 위
    #   `test_wire_snapshots_cover_every_api_v1_route` 가 목록을 함께 세는 이유다.
    # 2026-08-21 73 → 75: 존 시간표 창구 둘을 냈다(`GET`·`PUT …/zones/{zone_id}/schedule`).
    #   존마다 "언제 몇 도" 를 적는 첫 창구다(TG-265 1C, 슬라이스 Z).
    # 2026-08-21 75 → 76: 존 운영 모드 전환 창구를 냈다
    #   (`POST /mobile/zones/{zone_id}/operation-mode`). 사장님이 자동/수동을 고르고 복귀를
    #   예약하는 첫 창구다(TG-265 1C, 슬라이스 M).
    # 2026-08-21 76 → 79: 이력 창구 셋을 냈다 — 확장(`POST /mobile/feedback/{id}/expand`) ·
    #   되돌리기(`POST /mobile/schedule-changes/{group_id}/revert`) · 운영자 추적
    #   (`GET /dashboard/stores/{store_id}/schedule-changes`). 사장님이 값을 바꾸는 길 넷이
    #   여기서 다 서고, 무엇이 왜 바뀌었나를 운영자가 처음으로 읽는다(TG-265 1C, 슬라이스 H).
    #   되돌리기는 2026-08-24 에 다시 걷었다 — 아래 줄이 그 자리다.
    # 2026-08-24 79 → 79: **수가 안 바뀌고 한 자리가 갈렸다.** 시간표 저장이
    #   `PUT …/zones/{zone_id}/schedule`(존 전량 통짜 교체)에서
    #   `PATCH …/zones/{zone_id}/schedule` + `{"ops": [...]}`(전환점 하나씩 세우고 고치고
    #   지우기)로 옮겼다 — 통짜 교체면 값 하나를 바꾸는 호출자 셋이 존 전량을 다시 쓰고
    #   무엇이 바뀌었는지를 대조로 되찾아야 했다. 2026-08-17 의 `…/aircons` 와 같은 모양의
    #   교체이고, 개수만 보는 이 단언이 그런 교체를 못 잡는다는 것이 위
    #   `test_wire_snapshots_cover_every_api_v1_route` 가 목록을 함께 세는 이유다.
    # 2026-08-24 79 → 78: 되돌리기(`POST /mobile/schedule-changes/{group_id}/revert`)를
    #   걷었다. 사장님이 값을 바꾸는 길에서 *"무르기"* 를 빼고, 이력 표는 확장의 기준값 ·
    #   쿨다운의 마지막 조정 시각 · 운영자 추적 셋으로 남긴다.
    # 2026-09-15 81 → 82: 통계 탭 실측 시계열(`GET /mobile/zones/{zone_id}/readings`)을 냈다.
    #   앱이 그 그래프를 목 데이터로 지어내던 자리이고, 온도와 습도가 **한 창구**다
    #   (§C-뒤 C5). 78 과 81 사이는 이 주석에 기록이 없다 — 위 docstring 의 NOTE 가 진다.
    # 2026-09-15 82 → 83: 통계 탭 설정 이력(`GET /mobile/zones/{zone_id}/setpoint-history`)을
    #   냈다. 실측과 **창구를 가른 것**은 넓은 창에서 계단을 아예 안 그리기 때문이고, 한
    #   창구로 합치면 눈금 파라미터가 두 축에 다른 뜻으로 걸린다(§C-뒤 C6).
    # 2026-09-21 83 → 87: 허브 화이트리스트 창구 넷을 냈다 —
    #   배치(`POST …/hubs/{hub_id}/nodes`) · 되돌리기
    #   (`DELETE …/hubs/{hub_id}/nodes/{node_id}`) · 수동 동기화
    #   (`POST …/hubs/{hub_id}/whitelist/sync`) · 조회(`GET …/hubs/{hub_id}/whitelist`).
    #   관리자가 노드를 허브 밑에 미리 배치해 두는 첫 창구다.
    # 2026-11-04 87 → 86: 날 명령을 허브로 바로 쏘던 `POST /devices/hubs/{hub_id}/command` 를
    #   없앴다. 명령은 전부 기록된 행에서 제어 워커가 내보낸다. 이 경로는 성공 응답에 닿을 수조차
    #   없었다(본문이 multipart 로 해석돼 422 · 500 만 났다).
    # 2026-11-08 86 → 87: 로드 밸런서 헬스 체크(`GET /health/ready`)를 냈다. 앱이 떠 있어도 주 DB 에
    #   못 닿으면 503 을 내 그 대를 빼게 한다 — `/openapi.json` 은 DB 를 보지 않는다.
    assert len(_actual_routes()) == 87


def test_no_orphan_or_missing_snapshot_files():
    """스냅샷 **파일**과 `assert_wire` 호출이 1:1 인가.

    위 두 테스트는 라우트 목록만 본다 — 그래서 **라우트가 닫혀도 그 스냅샷 파일은 남는다.**
    실제로 그렇게 11일을 버틴 자리가 있었다: `POST /dashboard/users` 가 2026-07-28 에 501 로
    닫히면서 테스트가 `assert_wire` 대신 상태코드 단언으로 바뀌었는데,
    `dashboard_create_user.json`(200 + 회원 전체 페이로드)만 안 지워졌다. 아무도 안 읽으니
    깨지지도 않았고, 지금 API 가 안 내는 응답을 계약처럼 보이게 두고 있었다.

    `UPDATE_WIRE_SNAPSHOTS=1` 로 다시 구워도 안 밟히는 파일은 안 바뀌므로 그 방법으로도
    안 걸린다. 여기서 파일 이름을 직접 센다.
    """
    snapshot_dir = Path(__file__).parent / "__snapshots__"
    files = {p.stem for p in snapshot_dir.glob("*.json")}

    used: set[str] = set()
    for path in Path(__file__).parent.glob("test_wire_*.py"):
        used |= set(re.findall(r'assert_wire\(\s*"([^"]+)"', path.read_text(encoding="utf-8")))

    orphan = sorted(files - used)
    missing = sorted(used - files)

    assert not orphan, (
        "아무도 안 읽는 스냅샷 파일: "
        + ", ".join(orphan)
        + " — 라우트가 닫혔거나 단언 방식이 바뀐 자리다. 파일을 지워라."
    )
    assert not missing, (
        "파일 없는 assert_wire: "
        + ", ".join(missing)
        + " — UPDATE_WIRE_SNAPSHOTS=1 uv run pytest tests/wire 로 최초 기록하라."
    )
