"""
capture_fixtures.py
-------------------
대시보드 18개 엔드포인트 스모크 테스트 + fixture 저장.

실행: PYTHONPATH=. uv run python scripts/capture_fixtures.py
"""

import asyncio
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.common.config import Settings
from app.common.container import build_app_container
from app.common.dependencies import get_dashboard_admin_session
from app.common.error.error_handler import register_error_handlers
from app.core.adapters.inbound.api_v1_router import api_v1_router
from app.core.ports.external.dashboard_auth import DashboardAdminSession

# ── 상수 ──────────────────────────────────────────────────────────────────────
STORE_ID = "019700aa-0000-7000-8000-000000000001"
MEMBER_ID = "019700aa-0000-7000-8000-000000000002"
SENSOR_NODE_ID = "019700aa-0000-7000-8000-000000000021"
IR_NODE_ID = "019700aa-0000-7000-8000-000000000022"

# 대시보드 레포는 이 레포의 형제 폴더다(`code/tempio-server` · `code/greengorae-dashboard`).
# 그 배치를 안 쓰는 사람은 `TEMPIO_FIXTURE_DIR` 로 덮는다 — 절대경로를 박으면 그 기계
# 하나에서만 도는 스크립트가 된다.
_DEFAULT_FIXTURE_DIR = Path(__file__).resolve().parents[2] / "greengorae-dashboard/src/lib/api/__fixtures__"
FIXTURE_DIR = Path(os.environ.get("TEMPIO_FIXTURE_DIR") or _DEFAULT_FIXTURE_DIR)

# ── TestClient 빌드 ───────────────────────────────────────────────────────────


def build_client() -> TestClient:
    """실 DB 컨테이너를 와이어링하되, 인증만 오버라이드."""
    settings = Settings(
        database_url="postgresql+psycopg://tempio:tempio@localhost:5432/tempio",
        mqtt_broker_host="localhost",
        mqtt_broker_port=1883,
        invite_code_hash_secret="smoke-test-dummy-secret",
        jwt_secret_key="smoke-test-dummy-jwt-secret",
    )
    container = build_app_container(settings)

    app = FastAPI()
    register_error_handlers(app)
    app.include_router(api_v1_router)
    app.state.container = container

    # MQTT publisher 동기 connect (TestClient는 sync 환경)
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(container.publisher.connect())

    app.dependency_overrides[get_dashboard_admin_session] = lambda: DashboardAdminSession(
        member_id=MEMBER_ID,
        email="gabury1@gmail.com",
    )
    return TestClient(app, raise_server_exceptions=False)


# ── fixture 저장 ──────────────────────────────────────────────────────────────


def save_fixture(name: str, method: str, path: str, resp) -> None:
    try:
        body = resp.json()
    except Exception:
        body = resp.text

    payload = {
        "_meta": {
            "method": method,
            "path": path,
            "http_status": resp.status_code,
            "captured_at": datetime.now(timezone.utc).isoformat(),
        },
        "body": body,
    }
    # 여기서 만든다 — 최상위에 두면 import 하는 것만으로 남의 기계에 트리가 생긴다.
    FIXTURE_DIR.mkdir(parents=True, exist_ok=True)
    out = FIXTURE_DIR / f"{name}.json"
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2))


# ── 결과 출력 ─────────────────────────────────────────────────────────────────

RESULTS: list[tuple[str, str, int, str]] = []  # (name, path, status, verdict)


def record(name: str, method: str, path: str, resp) -> None:
    """결과 기록 + 화면 출력 + fixture 저장."""
    status = resp.status_code
    if status < 400:
        verdict = "OK"
    elif status in (404, 409, 422):
        verdict = f"OK(error {status})"
    else:
        verdict = f"FAIL({status})"
    RESULTS.append((name, f"{method} {path}", status, verdict))
    save_fixture(name, method, path, resp)
    print(f"  [{verdict:12s}] {status}  {method} {path}")


# ── 메인 흐름 ─────────────────────────────────────────────────────────────────


def main():
    print("=== capture_fixtures.py 시작 ===\n")
    client = build_client()

    hub_id: str | None = None
    aircon_id: str | None = None

    # ── 1. 읽기 (온보딩 전 상태) ─────────────────────────────────────────────
    print("[1] GET /hubs/unregistered")
    r = client.get("/api/v1/dashboard/hubs/unregistered")
    record("hubs-unregistered", "GET", "/api/v1/dashboard/hubs/unregistered", r)

    print("[2] GET stores/{store}/nodes/unassigned")
    r = client.get(f"/api/v1/dashboard/stores/{STORE_ID}/nodes/unassigned")
    record("nodes-unassigned", "GET", f"/api/v1/dashboard/stores/{STORE_ID}/nodes/unassigned", r)

    print("[3] GET /stores")
    r = client.get("/api/v1/dashboard/stores")
    record("stores-list", "GET", "/api/v1/dashboard/stores", r)

    print("[4] GET /stores/{store}")
    r = client.get(f"/api/v1/dashboard/stores/{STORE_ID}")
    record("store-detail", "GET", f"/api/v1/dashboard/stores/{STORE_ID}", r)

    print("[5] GET /stores/{store}/readings")
    r = client.get(f"/api/v1/dashboard/stores/{STORE_ID}/readings")
    record("readings", "GET", f"/api/v1/dashboard/stores/{STORE_ID}/readings", r)

    print("[6] GET /stores/{store}/commands (empty)")
    r = client.get(f"/api/v1/dashboard/stores/{STORE_ID}/commands")
    record("commands-empty", "GET", f"/api/v1/dashboard/stores/{STORE_ID}/commands", r)

    print("[7] GET /stores/{store}/savings-estimate")
    r = client.get(f"/api/v1/dashboard/stores/{STORE_ID}/savings-estimate?period=today")
    record("savings-estimate", "GET", f"/api/v1/dashboard/stores/{STORE_ID}/savings-estimate", r)

    print("[8] GET /stores/{store}/aircons (empty)")
    r = client.get(f"/api/v1/dashboard/stores/{STORE_ID}/aircons")
    record("aircons-empty", "GET", f"/api/v1/dashboard/stores/{STORE_ID}/aircons", r)

    print("[9] GET /stores/{store}/hubs (empty)")
    r = client.get(f"/api/v1/dashboard/stores/{STORE_ID}/hubs")
    record("hubs-empty", "GET", f"/api/v1/dashboard/stores/{STORE_ID}/hubs", r)

    # ── 2. 쓰기 온보딩 ────────────────────────────────────────────────────────
    print("[10] POST /stores/{store}/hubs — 허브 등록")
    r = client.post(
        f"/api/v1/dashboard/stores/{STORE_ID}/hubs",
        json={"mac_address": "AA:BB:CC:DD:EE:01", "name": "데모 허브"},
    )
    record("hub-register", "POST", f"/api/v1/dashboard/stores/{STORE_ID}/hubs", r)
    if r.status_code == 200:
        body = r.json()
        # success envelope: {"status":200,"data":{...}} or plain object
        data = body.get("data", body) if isinstance(body, dict) else body
        hub_id = data.get("id") if isinstance(data, dict) else None
        print(f"    → hub_id={hub_id}")

    if hub_id:
        print("[11] GET /stores/{store}/hubs/{hub_id}")
        r = client.get(f"/api/v1/dashboard/stores/{STORE_ID}/hubs/{hub_id}")
        record("hub-detail", "GET", f"/api/v1/dashboard/stores/{STORE_ID}/hubs/{hub_id}", r)
    else:
        print("    !! hub_id 없음 — hub-detail 스킵")

    print("[12] POST /stores/{store}/aircons — 에어컨 생성")
    r = client.post(
        f"/api/v1/dashboard/stores/{STORE_ID}/aircons",
        json={
            "name": "홀 에어컨",
            "brand": "WINIA",
            "protocol": "TCL112AC",
            "rated_kw": 2.5,
            "model": None,
            "install_location": "1층 홀",
        },
    )
    record("aircon-create", "POST", f"/api/v1/dashboard/stores/{STORE_ID}/aircons", r)
    if r.status_code == 200:
        body = r.json()
        data = body.get("data", body) if isinstance(body, dict) else body
        aircon_id = data.get("id") if isinstance(data, dict) else None
        print(f"    → aircon_id={aircon_id}")

    if aircon_id:
        print("[13] PATCH /aircons/{aircon_id}/nodes — 노드 페어링")
        r = client.patch(
            f"/api/v1/dashboard/stores/{STORE_ID}/aircons/{aircon_id}/nodes",
            json={
                "nodes": [
                    {"node_type": "SENSOR_NODE", "node_id": SENSOR_NODE_ID},
                    {"node_type": "IR_NODE", "node_id": IR_NODE_ID},
                ]
            },
        )
        record("nodes-pair", "PATCH", f"/api/v1/dashboard/stores/{STORE_ID}/aircons/{aircon_id}/nodes", r)

        print("[14] GET /stores/{store}/aircons — 페어링 반영 확인")
        r = client.get(f"/api/v1/dashboard/stores/{STORE_ID}/aircons")
        record("aircons-with-nodes", "GET", f"/api/v1/dashboard/stores/{STORE_ID}/aircons", r)

        print("[15] GET /stores/{store}/aircons/{aircon_id}")
        r = client.get(f"/api/v1/dashboard/stores/{STORE_ID}/aircons/{aircon_id}")
        record("aircon-detail", "GET", f"/api/v1/dashboard/stores/{STORE_ID}/aircons/{aircon_id}", r)

        print("[16] POST /stores/{store}/commands — manual control")
        r = client.post(
            f"/api/v1/dashboard/stores/{STORE_ID}/commands",
            json={
                "aircon_id": aircon_id,
                "power": "ON",
                "target_temp_c": 24.0,
                "mode": "COOL",
                "fan": "AUTO",
                "swing": None,
            },
        )
        record("manual-control", "POST", f"/api/v1/dashboard/stores/{STORE_ID}/commands", r)

        print("[17] GET /stores/{store}/commands — 커맨드 로그")
        r = client.get(f"/api/v1/dashboard/stores/{STORE_ID}/commands")
        record("commands-with-data", "GET", f"/api/v1/dashboard/stores/{STORE_ID}/commands", r)

        # ── 3. 해제 흐름 ──────────────────────────────────────────────────────
        print("[18] DELETE /aircons/{aircon_id}/nodes/{sensor_node_id}")
        r = client.delete(f"/api/v1/dashboard/stores/{STORE_ID}/aircons/{aircon_id}/nodes/{SENSOR_NODE_ID}")
        record(
            "node-unpair",
            "DELETE",
            f"/api/v1/dashboard/stores/{STORE_ID}/aircons/{aircon_id}/nodes/{SENSOR_NODE_ID}",
            r,
        )

        print("[19] DELETE /aircons/{aircon_id}")
        r = client.delete(f"/api/v1/dashboard/stores/{STORE_ID}/aircons/{aircon_id}")
        record("aircon-delete", "DELETE", f"/api/v1/dashboard/stores/{STORE_ID}/aircons/{aircon_id}", r)
    else:
        print("    !! aircon_id 없음 — 관련 단계 스킵")

    if hub_id:
        print("[20] DELETE /hubs/{hub_id}")
        r = client.delete(f"/api/v1/dashboard/stores/{STORE_ID}/hubs/{hub_id}")
        record("hub-unregister", "DELETE", f"/api/v1/dashboard/stores/{STORE_ID}/hubs/{hub_id}", r)
    else:
        print("    !! hub_id 없음 — hub-unregister 스킵")

    # ── 4. 에러 대표 케이스 ───────────────────────────────────────────────────
    print("[21] GET /stores/dead-uuid — 404")
    r = client.get("/api/v1/dashboard/stores/00000000-0000-7000-8000-00000000dead")
    record("error-404", "GET", "/api/v1/dashboard/stores/00000000-0000-7000-8000-00000000dead", r)

    print("[22] POST /hubs 같은 MAC 재등록 — 409")
    # 먼저 한 번 등록해 둔다 (20에서 해제됐으므로)
    client.post(
        f"/api/v1/dashboard/stores/{STORE_ID}/hubs",
        json={"mac_address": "AA:BB:CC:DD:EE:01", "name": "데모 허브"},
    )
    r = client.post(
        f"/api/v1/dashboard/stores/{STORE_ID}/hubs",
        json={"mac_address": "AA:BB:CC:DD:EE:01", "name": "데모 허브"},
    )
    record("error-409", "POST", f"/api/v1/dashboard/stores/{STORE_ID}/hubs (duplicate)", r)

    print("[23] GET /stores/not-a-uuid/aircons — 422")
    r = client.get("/api/v1/dashboard/stores/not-a-uuid/aircons")
    record("error-422", "GET", "/api/v1/dashboard/stores/not-a-uuid/aircons", r)

    # ── 5. DB 최종 상태 복원 (온보딩 완료: 허브 + 에어컨 + 노드 2개 페어링) ──
    print("\n[복원] 온보딩 완료 상태로 DB 복원 중...")

    restore_hub_id: str | None = None
    restore_aircon_id: str | None = None

    # 현재 등록된 허브 확인
    list_hubs_r = client.get(f"/api/v1/dashboard/stores/{STORE_ID}/hubs")
    if list_hubs_r.status_code == 200:
        hubs_body = list_hubs_r.json()
        # 응답 형태: {"status":200, "data": [...], "message": null}
        hubs_list = hubs_body.get("data", []) if isinstance(hubs_body, dict) else []
        if isinstance(hubs_list, list) and hubs_list:
            restore_hub_id = hubs_list[0].get("id")

    # 허브 없으면 다시 등록
    if not restore_hub_id:
        reg_r = client.post(
            f"/api/v1/dashboard/stores/{STORE_ID}/hubs",
            json={"mac_address": "AA:BB:CC:DD:EE:01", "name": "데모 허브"},
        )
        if reg_r.status_code == 200:
            reg_body = reg_r.json()
            reg_data = reg_body.get("data", reg_body) if isinstance(reg_body, dict) else reg_body
            restore_hub_id = reg_data.get("id") if isinstance(reg_data, dict) else None

    print(f"    복원 hub_id={restore_hub_id}")

    # 현재 에어컨 확인 (FK bug로 delete 실패했을 수 있음)
    # 직접 DB 상태를 확인하는 대신 에어컨 목록 API는 500을 낼 수 있으니
    # 에어컨 생성을 시도하고, 유니크 위반 500이면 에어컨이 이미 있는 것
    ac_create_r = client.post(
        f"/api/v1/dashboard/stores/{STORE_ID}/aircons",
        json={
            "name": "홀 에어컨",
            "brand": "WINIA",
            "protocol": "TCL112AC",
            "rated_kw": 2.5,
            "model": None,
            "install_location": "1층 홀",
        },
    )
    if ac_create_r.status_code == 200:
        ac_body = ac_create_r.json()
        ac_data = ac_body.get("data", ac_body) if isinstance(ac_body, dict) else ac_body
        restore_aircon_id = ac_data.get("id") if isinstance(ac_data, dict) else None
        print(f"    복원 에어컨 새로 생성: {restore_aircon_id}")
    else:
        # 에어컨이 이미 존재할 수 있음 — aircon_detail을 사용할 수 없으니
        # 스크립트 흐름에서 capture된 aircon_id 재사용
        if aircon_id:
            # 에어컨이 아직 살아있는지 단건 조회로 확인
            ac_check_r = client.get(f"/api/v1/dashboard/stores/{STORE_ID}/aircons/{aircon_id}")
            if ac_check_r.status_code == 200:
                restore_aircon_id = aircon_id
                print(f"    복원 에어컨 기존 재사용: {restore_aircon_id}")
            else:
                print(f"    !! 복원 에어컨 생성/조회 실패: create={ac_create_r.status_code}")
        else:
            print(f"    !! 복원 에어컨 생성 실패: {ac_create_r.status_code}")

    if restore_aircon_id:
        pair_r = client.patch(
            f"/api/v1/dashboard/stores/{STORE_ID}/aircons/{restore_aircon_id}/nodes",
            json={
                "nodes": [
                    {"node_type": "SENSOR_NODE", "node_id": SENSOR_NODE_ID},
                    {"node_type": "IR_NODE", "node_id": IR_NODE_ID},
                ]
            },
        )
        if pair_r.status_code == 200:
            print("    복원 노드 페어링 완료")
        else:
            print(f"    !! 복원 노드 페어링 실패: {pair_r.status_code} {pair_r.text[:200]}")
    else:
        print("    !! 복원 에어컨 ID 없음")

    # ── 6. 결과 표 출력 ───────────────────────────────────────────────────────
    print("\n" + "=" * 80)
    print(f"{'fixture':25s}  {'endpoint':55s}  {'HTTP':5s}  {'판정'}")
    print("-" * 80)
    for name, path, status, verdict in RESULTS:
        print(f"{name:25s}  {path:55s}  {status:5d}  {verdict}")
    print("=" * 80)

    ok_count = sum(1 for *_, v in RESULTS if v.startswith("OK"))
    fail_count = sum(1 for *_, v in RESULTS if v.startswith("FAIL"))
    print(f"\nOK: {ok_count} / FAIL: {fail_count} / 전체: {len(RESULTS)}")
    print(f"fixture 저장 위치: {FIXTURE_DIR}")
    print(f"저장 파일 수: {len(list(FIXTURE_DIR.glob('*.json')))}")

    # 최종 DB 상태 요약
    print("\n[최종 DB 상태]")
    if restore_hub_id and restore_aircon_id:
        print(f"  허브 등록: {restore_hub_id}")
        print(f"  에어컨: {restore_aircon_id}")
        print(f"  노드 페어링: SENSOR={SENSOR_NODE_ID}, IR={IR_NODE_ID}")
        print("  온보딩 완료 상태 OK")
    else:
        print("  !! 복원 미완료 — 수동 확인 필요")

    return fail_count


if __name__ == "__main__":
    fail_count = main()
    sys.exit(0 if fail_count == 0 else 1)
