"""TG-148 사이클2 통합 테스트 — Store Schedule + Control Overrides API.

로컬 Postgres(compose)가 떠 있을 때만 실행. 없으면 pytest.skip.
Alembic head(20260703_0001 포함)까지 마이그레이션이 적용돼 있어야 한다.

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

  O1  POST /control/overrides kind=off → 201(status='active' or 'scheduled')
  O2  GET  /control/overrides → 목록 조회
  O3  DELETE /control/overrides/{id} → status='cancelled'
  O4  POST /control/overrides kind=setpoint payload 있음 → 생성
  O6  GET  /control → 현재 상태 조회 (phase는 항상 'controlling' 고정)
  O7  POST /control/overrides kind=setpoint, 영업 외 → 422 (09 시나리오 O4)
"""
from __future__ import annotations

from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from app.common.error.error_handler import register_error_handlers
from app.core.adapters.inbound.dashboard_router import dashboard_router
from app.core.adapters.outbound.persistence.postgres_control_override_repository import (
    PostgresControlOverrideRepository,
)
from app.core.adapters.outbound.persistence.postgres_repo import PostgresRepository
from app.core.application.control.get_control_status_usecase import GetControlStatusUsecase
from app.core.application.store.get_store_schedule_usecase import GetStoreScheduleUsecase
from app.core.application.control.manage_override_usecase import ManageOverrideUsecase
from app.core.application.store.save_store_schedule_usecase import SaveStoreScheduleUsecase
from app.core.ports.dashboard_auth import DashboardAdminSession
from app.common.dependencies import (
    get_dashboard_admin_session,
    get_get_control_status_usecase,
    get_get_store_schedule_usecase,
    get_manage_override_usecase,
    get_save_store_schedule_usecase,
)

DB_URL = "postgresql+psycopg://tempio:tempio@localhost:5432/tempio"

STORE_ID = UUID("019700ff-0000-7000-8000-00000000014b")
FAKE_SESSION = DashboardAdminSession(member_id="test", email="test@test.com")


# ────────────────────────────────────────────────────────────────────────────
# 기반 헬퍼
# ────────────────────────────────────────────────────────────────────────────

def _make_engine():
    engine = create_engine(DB_URL)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
            # 마이그레이션 20260703_0001 적용 여부 확인 — 미적용이면 skip
            exists = conn.execute(
                text(
                    """
                    SELECT EXISTS(
                        SELECT 1 FROM information_schema.tables
                        WHERE table_name = 'control_overrides'
                    )
                    """
                )
            ).scalar()
            if not exists:
                pytest.skip(
                    "control_overrides table not found "
                    "— migration 20260703_0001 not applied yet"
                )
    except Exception:
        pytest.skip("local postgres unavailable")
    return engine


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
            text(
                "DELETE FROM control_overrides WHERE store_id = cast(:id as uuid)"
            ),
            {"id": str(STORE_ID)},
        )
        conn.execute(
            text("DELETE FROM stores WHERE id = cast(:id as uuid)"),
            {"id": str(STORE_ID)},
        )


def _build_client(engine) -> TestClient:
    repo = PostgresRepository(DB_URL)
    override_repo = PostgresControlOverrideRepository(engine)

    get_schedule_uc = GetStoreScheduleUsecase(repo)
    save_schedule_uc = SaveStoreScheduleUsecase(repo)
    get_status_uc = GetControlStatusUsecase(
        override_repo=override_repo,
        sensor_repo=repo,
    )
    manage_uc = ManageOverrideUsecase(
        override_repo=override_repo,
        sensor_repo=repo,
    )

    app = FastAPI()
    register_error_handlers(app)
    app.include_router(dashboard_router, prefix="/api/v1")

    app.dependency_overrides[get_dashboard_admin_session] = lambda: FAKE_SESSION
    app.dependency_overrides[get_get_store_schedule_usecase] = lambda: get_schedule_uc
    app.dependency_overrides[get_save_store_schedule_usecase] = lambda: save_schedule_uc
    app.dependency_overrides[get_get_control_status_usecase] = lambda: get_status_uc
    app.dependency_overrides[get_manage_override_usecase] = lambda: manage_uc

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
        "peaks": [
            {"start": "14:00", "end": "17:00", "target_c": 23.0}
        ],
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
            "special_days": [
                {"date": "2026-12-26", "kind": "custom"}
            ],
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


def test_v8_put_schedule_strips_past_special_days(client):
    """V8: 과거 날짜 special_days가 저장 시 자동 제거."""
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
    data = resp.json()["data"]
    dates = [sd["date"] for sd in data["operating"]["special_days"]]
    assert "2020-01-01" not in dates
    assert "2099-12-25" in dates


def test_v9_get_schedule_store_not_found(client):
    """V9: 없는 매장 → 404."""
    unknown = "019700ff-0000-7000-8000-000000099999"
    resp = client.get(f"/api/v1/dashboard/stores/{unknown}/schedule")
    assert resp.status_code == 404


# ────────────────────────────────────────────────────────────────────────────
# O1~O6 : Override CRUD 왕복
# ────────────────────────────────────────────────────────────────────────────

def test_o1_create_off_override(client):
    """O1: kind=off 생성 → 200, status active 또는 scheduled."""
    resp = client.post(
        f"{_BASE}/control/overrides",
        json={"kind": "off"},
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["kind"] == "off"
    assert data["status"] in ("active", "scheduled")
    assert data["effective_until"] is None


def test_o2_list_overrides(client):
    """O2: 생성 후 목록 조회."""
    client.post(f"{_BASE}/control/overrides", json={"kind": "off"})
    resp = client.get(f"{_BASE}/control/overrides")
    assert resp.status_code == 200
    items = resp.json()["data"]
    assert any(o["kind"] == "off" for o in items)


def test_o3_cancel_override(client):
    """O3: 생성 후 DELETE → status='cancelled'."""
    create_resp = client.post(
        f"{_BASE}/control/overrides",
        json={"kind": "on", "effective_until": "2099-12-31T23:00:00+09:00"},
    )
    assert create_resp.status_code == 200
    override_id = create_resp.json()["data"]["id"]

    del_resp = client.delete(f"{_BASE}/control/overrides/{override_id}")
    assert del_resp.status_code == 200
    assert del_resp.json()["data"]["status"] == "cancelled"


def test_o4_create_setpoint_override(client):
    """O4: kind=setpoint → effective_until이 서버 계산 영업종료 시각.

    실행 시각 비결정성 제거: 오늘을 special_day(custom 00:00~24:00)로 고정
    → 항상 영업 중(가드 통과) + close="24:00" → effective_until = 당일 KST 자정(익일 00:00).
    """
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo

    KST = ZoneInfo("Asia/Seoul")
    today = datetime.now(KST).date()

    always_open_today = {
        **_VALID_SCHEDULE,
        "operating": {
            **_VALID_SCHEDULE["operating"],
            "special_days": [
                {
                    "date": today.isoformat(),
                    "kind": "custom",
                    "open": "00:00",
                    "close": "24:00",
                    "label": "테스트 상시영업",
                },
            ],
        },
    }
    put_resp = client.put(f"{_BASE}/schedule", json=always_open_today)
    assert put_resp.status_code == 200

    resp = client.post(
        f"{_BASE}/control/overrides",
        json={"kind": "setpoint", "payload": {"target_temp_c": 22.0}},
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["kind"] == "setpoint"
    assert data["payload"]["target_temp_c"] == 22.0
    assert data["effective_until"] is not None

    # effective_until 파싱 및 정확성 검증
    until_dt = datetime.fromisoformat(data["effective_until"])
    assert until_dt.tzinfo is not None, "effective_until must be tz-aware"
    until_kst = until_dt.astimezone(KST)

    # close="24:00" → 당일 KST 자정(익일 00:00)
    assert until_kst.date() == today + timedelta(days=1)
    assert (until_kst.hour, until_kst.minute, until_kst.second) == (0, 0, 0)


def test_o6_get_control_status(client):
    """O6: GET /control → phase + overrides + zones 반환. phase는 항상 'controlling' 고정."""
    resp = client.get(f"{_BASE}/control")
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert "phase" in data
    assert "active_overrides" in data
    assert "scheduled_overrides" in data
    assert "zones" in data
    assert data["phase"] == "controlling"


def test_o7_setpoint_rejected_outside_business_hours(client):
    """O7 (09-O4): 영업 외 시간 setpoint → 422. off는 허용."""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    today = datetime.now(ZoneInfo("Asia/Seoul")).date().isoformat()
    closed_today = {
        **_VALID_SCHEDULE,
        "operating": {
            **_VALID_SCHEDULE["operating"],
            "special_days": [{"date": today, "kind": "closed", "label": "임시휴무"}],
        },
    }
    put_resp = client.put(f"{_BASE}/schedule", json=closed_today)
    assert put_resp.status_code == 200

    # setpoint → 422 (영업 외 온도 조정은 무의미 — 성공처럼 보이면 안 됨)
    resp = client.post(
        f"{_BASE}/control/overrides",
        json={"kind": "setpoint", "payload": {"target_temp_c": 22.0}},
    )
    assert resp.status_code == 422

    # off는 영업 외에도 허용 (킬 스위치)
    off_resp = client.post(f"{_BASE}/control/overrides", json={"kind": "off"})
    assert off_resp.status_code == 200


def test_o9_probe_kind_rejected_as_gone(client):
    """kind=probe는 410 Gone 임시 다리로 거절된다.

    HACK 다리(OVERRIDE_PROBE_DISCONTINUED): FE가 열분석 버튼을 제거하고
    다리를 철거하면 이 테스트도 함께 삭제할 것.
    """
    resp = client.post(f"{_BASE}/control/overrides", json={"kind": "probe"})
    assert resp.status_code == 410
