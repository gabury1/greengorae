"""TG-148 사이클2 통합 테스트 — Store Schedule API.

로컬 Postgres(compose)가 떠 있을 때만 실행 — 없으면 skip.
가드 계약(스킵/실패 조건)은 `tests/integration/conftest.py` 한 곳에 있다.
Alembic head까지 마이그레이션이 적용돼 있어야 한다.

시나리오:
  V1  PUT /schedule — 유효한 스케줄 저장 → 200 + 재조회 일치
  V2  PUT /schedule — hours 역전(open >= close) → 422
  V3  PUT /schedule — peaks 겹침 → 422
  V4  PUT /schedule — special_days 날짜 중복 → 422
  V5  PUT /schedule — kind=custom인데 open/close 없음 → 422
  V6  PUT /schedule — 온도 범위 밖 → 422
  V7  GET /schedule — 저장 후 재조회 일치
  V8  PUT /schedule — 과거 special_days 자동 제거
  V9  GET /schedule — 매장 없음 → 404
  O6  GET  /control → 현재 상태 조회 (phase는 항상 'controlling' 고정)

WHY Override 시나리오(O1~O4·O7·O9)가 없나: control_override 계열(도메인·포트·저장소·
ManageOverrideUsecase)은 「사용처 0 경로 정리」(작업 R, 2026-07-27)로 철거됐다.
O6만 남긴 이유는 GetControlStatusUsecase 자체는 살아 있는 경로라서다(override 필드만
빠졌다).
"""

from __future__ import annotations

from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.common.error.error_handler import register_error_handlers
from app.core.adapters.inbound.dashboard_router import dashboard_router
from app.core.adapters.outbound.persistence.queries.postgres_control_aircon_queries import (
    PostgresControlAirconQueries,
)
from app.core.adapters.outbound.persistence.queries.postgres_store_queries import PostgresStoreQueries
from app.core.adapters.outbound.persistence.repositories.postgres_store_repository import (
    PostgresStoreRepository,
)
from app.core.application.control.get_control_status_usecase import GetControlStatusUsecase
from app.core.application.store import GetStoreScheduleUsecase
from app.core.application.store import SaveStoreScheduleUsecase
from app.core.ports.external.dashboard_auth import DashboardSession
from app.common.dependencies import (
    get_dashboard_admin_session,
    get_get_control_status_usecase,
    get_get_store_schedule_usecase,
    get_save_store_schedule_usecase,
)

from tests.integration.conftest import make_integration_engine


from tests.integration.conftest import DB_URL

STORE_ID = UUID("019700ff-0000-7000-8000-00000000014b")
FAKE_SESSION = DashboardSession(member_id="test", email="test@test.com", is_platform_admin=True)


# ────────────────────────────────────────────────────────────────────────────
# 기반 헬퍼
# ────────────────────────────────────────────────────────────────────────────


def _make_engine():
    return make_integration_engine(DB_URL)


def _ensure_store(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO stores (id, name, address, region, store_type, status)
                VALUES (:id, 'TG148 통합테스트 매장', '주소', '지역', 'CAFE', 'ACTIVE')
                ON CONFLICT (id) DO NOTHING
                """
            ),
            {"id": str(STORE_ID)},
        )


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text("DELETE FROM stores WHERE id = cast(:id as uuid)"),
            {"id": str(STORE_ID)},
        )


def _build_client(engine) -> TestClient:
    store_repo = PostgresStoreRepository(sessionmaker(engine))
    # 조회는 정본이 아니라 조회 포트다 — 깨진 `schedule` JSONB 를 빈 값으로 강하하는
    # 관용이 **읽기 전용**이어야 하기 때문이다(정본 U 의 복원은 엄격하다).
    store_queries = PostgresStoreQueries(
        sessionmaker(engine),
        device_offline_threshold_seconds=90,
        hub_offline_threshold_seconds=90,
        pause_automation_window_minutes=30,
    )
    control_aircon_queries = PostgresControlAirconQueries(sessionmaker(engine))

    get_schedule_uc = GetStoreScheduleUsecase(store_queries)
    save_schedule_uc = SaveStoreScheduleUsecase(store_repo)
    get_status_uc = GetControlStatusUsecase(aircon_queries=control_aircon_queries)

    app = FastAPI()
    register_error_handlers(app)
    app.include_router(dashboard_router, prefix="/api/v1")

    app.dependency_overrides[get_dashboard_admin_session] = lambda: FAKE_SESSION
    app.dependency_overrides[get_get_store_schedule_usecase] = lambda: get_schedule_uc
    app.dependency_overrides[get_save_store_schedule_usecase] = lambda: save_schedule_uc
    app.dependency_overrides[get_get_control_status_usecase] = lambda: get_status_uc

    return TestClient(app)


# ────────────────────────────────────────────────────────────────────────────
# Fixture
# ────────────────────────────────────────────────────────────────────────────


@pytest.fixture()
def client():
    engine = _make_engine()
    _cleanup(engine)
    _ensure_store(engine)
    cli = _build_client(engine)
    yield cli
    _cleanup(engine)
    engine.dispose()


_BASE = f"/api/v1/dashboard/stores/{STORE_ID}"

_VALID_SCHEDULE = {
    "operating": {
        "hours": [
            {"days": [1, 2, 3, 4, 5], "open": "10:00", "close": "22:00"},
            {"days": [6], "open": "11:00", "close": "20:00"},
        ],
        "special_days": [],
        "closed_on_holidays": False,
    },
    "temperature": {
        "default_c": 24.0,
        "peaks": [{"start": "14:00", "end": "17:00", "target_c": 23.0}],
    },
}


# ────────────────────────────────────────────────────────────────────────────
# V1~V9 : PUT /schedule 검증
# ────────────────────────────────────────────────────────────────────────────


def test_v1_put_schedule_valid(client):
    """V1: 유효한 스케줄 저장 → 200."""
    resp = client.put(f"{_BASE}/schedule", json=_VALID_SCHEDULE)
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["operating"]["hours"][0]["open"] == "10:00"
    assert data["temperature"]["default_c"] == 24.0


def test_v2_put_schedule_hours_reversed(client):
    """V2: open >= close 역전 → 422."""
    bad = {
        **_VALID_SCHEDULE,
        "operating": {
            **_VALID_SCHEDULE["operating"],
            "hours": [{"days": [1], "open": "22:00", "close": "10:00"}],
        },
    }
    resp = client.put(f"{_BASE}/schedule", json=bad)
    assert resp.status_code == 422


def test_v3_put_schedule_peaks_overlap(client):
    """V3: peaks 겹침 → 422."""
    bad = {
        **_VALID_SCHEDULE,
        "temperature": {
            "default_c": 24.0,
            "peaks": [
                {"start": "14:00", "end": "17:00", "target_c": 23.0},
                {"start": "16:00", "end": "18:00", "target_c": 22.0},
            ],
        },
    }
    resp = client.put(f"{_BASE}/schedule", json=bad)
    assert resp.status_code == 422


def test_v4_put_schedule_special_day_duplicate_date(client):
    """V4: special_days 날짜 중복 → 422 (OperatingSchedule.validate_no_special_day_duplicate)."""
    dup = {
        **_VALID_SCHEDULE,
        "operating": {
            **_VALID_SCHEDULE["operating"],
            "special_days": [
                {"date": "2026-12-25", "kind": "closed"},
                {"date": "2026-12-25", "kind": "closed"},
            ],
        },
    }
    resp = client.put(f"{_BASE}/schedule", json=dup)
    assert resp.status_code == 422


def test_v5_put_schedule_custom_missing_times(client):
    """V5: kind=custom인데 open/close 누락 → 422."""
    bad = {
        **_VALID_SCHEDULE,
        "operating": {
            **_VALID_SCHEDULE["operating"],
            "special_days": [{"date": "2026-12-26", "kind": "custom"}],
        },
    }
    resp = client.put(f"{_BASE}/schedule", json=bad)
    assert resp.status_code == 422


def test_v6_put_schedule_temp_out_of_range(client):
    """V6: TemperatureSchedule.default_c 범위 밖 (허용: 10~40℃) → 422."""
    bad = {
        **_VALID_SCHEDULE,
        "temperature": {
            "default_c": 99.0,  # 허용 범위(10~40℃) 초과
            "peaks": [],
        },
    }
    resp = client.put(f"{_BASE}/schedule", json=bad)
    assert resp.status_code == 422


def test_v7_get_schedule_roundtrip(client):
    """V7: PUT 후 GET 재조회 일치."""
    client.put(f"{_BASE}/schedule", json=_VALID_SCHEDULE)
    resp = client.get(f"{_BASE}/schedule")
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert len(data["operating"]["hours"]) == 2
    assert data["temperature"]["peaks"][0]["target_c"] == 23.0


def test_v8_put_schedule_keeps_past_special_days(client):
    """V8: 과거 날짜 special_days도 보낸 대로 저장된다 — 서버가 지우지 않는다.

    전에는 저장 시 `strip_past_special_days` 로 자동 제거했다. 2026-08-04 에 그 함수를
    걷었다 — 걷은 근거 셋(제어 영향·JSONB 비대·화면 노이즈)이 실측에서 전부 무너졌고
    (제어가 이 스케줄을 읽지 않았고, 프로덕션 3개 매장 전부 `special_days` 0건이라
    비대도 화면 노이즈도 없었다), 사용자가 명시해 보낸 것을 서버가 조용히 지우는
    모양이었다. 그 근거를 적어 두고 있던 매장 스케줄 판정 서비스는 2026-08-25 에
    호출부 0 으로 함께 걷혔다.
    """
    with_past = {
        **_VALID_SCHEDULE,
        "operating": {
            **_VALID_SCHEDULE["operating"],
            "special_days": [
                {"date": "2020-01-01", "kind": "closed", "label": "과거"},
                {"date": "2099-12-25", "kind": "closed", "label": "미래"},
            ],
        },
    }
    resp = client.put(f"{_BASE}/schedule", json=with_past)
    assert resp.status_code == 200
    dates = [sd["date"] for sd in resp.json()["data"]["operating"]["special_days"]]
    assert dates == ["2020-01-01", "2099-12-25"]

    # 되읽어도 그대로다 — 조회 쪽 걷기도 함께 지웠으므로 저장값과 응답이 어긋나지 않는다.
    dates_after = [
        sd["date"] for sd in client.get(f"{_BASE}/schedule").json()["data"]["operating"]["special_days"]
    ]
    assert dates_after == ["2020-01-01", "2099-12-25"]


def test_v9_get_schedule_store_not_found(client):
    """V9: 없는 매장 → 404."""
    unknown = "019700ff-0000-7000-8000-000000099999"
    resp = client.get(f"/api/v1/dashboard/stores/{unknown}/schedule")
    assert resp.status_code == 404


# ────────────────────────────────────────────────────────────────────────────
# O6 : GET /control
# ────────────────────────────────────────────────────────────────────────────


def test_o6_get_control_status(client):
    """O6: GET /control → phase + aircons 반환. phase는 항상 'controlling' 고정."""
    resp = client.get(f"{_BASE}/control")
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert "phase" in data
    assert "aircons" in data
    assert data["phase"] == "controlling"
