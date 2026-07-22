from __future__ import annotations

from decimal import Decimal
from typing import Any

from app.core.adapters.outbound.persistence.postgres_repo import PostgresRepository
from app.core.adapters.outbound.persistence.postgres_store_repository import PostgresStoreRepository


class FakeResult:
    def __init__(
        self,
        row: dict[str, Any] | None = None,
        rows: list[dict[str, Any]] | None = None,
    ):
        self.row = row
        self.rows = rows or []

    def mappings(self) -> "FakeResult":
        return self

    def first(self) -> dict[str, Any] | None:
        return self.row

    def all(self) -> list[dict[str, Any]]:
        return self.rows

    def scalar_one(self):
        return 1


class FakeExecutor:
    """engine.connect()/begin() 과 session_factory() 양쪽이 여는 컨텍스트의 대역."""

    def __init__(self, db: "FakeDb"):
        self.db = db

    def execute(self, statement, params: dict[str, Any] | None = None) -> FakeResult:
        sql = str(statement)
        self.db.calls.append((sql, params or {}))
        lowered = sql.lower()
        if "from stores s" in lowered and "cp.min_target_temp" in lowered and "latest_sensor" not in lowered:
            # get_store_settings 조회 — home_snapshot 쿼리(latest_sensor 포함)와 구분한다.
            # 범위 밖 legacy 온도(min=10, max=40)를 주입해 읽기 경로가 검증으로 500나지
            # 않고 저장값을 보존하는지 검증한다.
            return FakeResult(self.db.settings_row)
        if "from stores s" in lowered and "latest_sensor.temperature" in lowered:
            return FakeResult(
                {
                    "store_id": "store-1",
                    "store_name": "A PC방",
                    "store_status": "ACTIVE",
                    "active_policy_exists": True,
                    "min_target_temp": Decimal("24.0"),
                    "max_target_temp": Decimal("27.0"),
                    "latest_temperature_c": Decimal("25.0"),
                    "latest_humidity_percent": Decimal("48.0"),
                    "latest_sensor_seen_at": None,
                    "pause_reflected_at": None,
                    "last_applied_at": None,
                    "ac_count": 2,
                    "rated_power_kw": Decimal("3.2"),
                    "avoided_runtime_min": 20,
                }
            )
        return FakeResult(rows=[])

    def commit(self) -> None:
        self.db.commits += 1

    def __enter__(self) -> "FakeExecutor":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        return None


class FakeDb:
    """엔진(connect/begin)과 sessionmaker(호출) 양쪽 대역 — 실행 기록을 공유한다."""

    def __init__(self):
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.commits = 0
        self.settings_row: dict[str, Any] | None = {
            "business_hours": None,
            "min_target_temp": Decimal("24.0"),
            "max_target_temp": Decimal("27.0"),
        }

    def begin(self) -> FakeExecutor:
        return FakeExecutor(self)

    def connect(self) -> FakeExecutor:
        return FakeExecutor(self)

    def __call__(self) -> FakeExecutor:
        return FakeExecutor(self)


def build_repo(monkeypatch):
    db = FakeDb()
    monkeypatch.setattr(
        "app.core.adapters.outbound.persistence.postgres_repo.create_engine", lambda *args, **kwargs: db
    )
    return PostgresRepository("postgresql://tempio"), db


def build_store_repo():
    db = FakeDb()
    return PostgresStoreRepository(db), db


def test_recent_event_sources_query_uses_feedback_and_device_commands_only(monkeypatch):
    repo, db = build_repo(monkeypatch)

    repo.list_mobile_recent_event_sources("store-1")

    joined_sql = "\n".join(sql.lower() for sql, _ in db.calls)
    assert "from comfort_feedback" in joined_sql
    assert "from device_commands" in joined_sql
    assert "settings_update" not in joined_sql
    assert "order by created_at desc" in joined_sql
    assert "limit :limit" in joined_sql


def test_mobile_home_snapshot_queries_recent_pause_and_savings_inputs():
    repo, db = build_store_repo()

    snapshot = repo.get_store_status_snapshot("store-1")

    assert snapshot is not None
    assert snapshot.rated_power_kw == 3.2
    assert snapshot.avoided_runtime_min == 20
    joined_sql = "\n".join(sql.lower() for sql, _ in db.calls)
    assert "cf.created_at >= now() - interval '30 minutes'" in joined_sql
    assert "control_decisions" in joined_sql
    assert "reasoning->>'avoided_runtime_min'" in joined_sql
    assert "null::numeric as rated_power_kw" not in joined_sql
    assert "null::integer as avoided_runtime_min" not in joined_sql


def test_get_store_settings_preserves_out_of_range_stored_temps():
    # 회귀: control_policies엔 16~30 CHECK가 없어 범위 밖 legacy 온도가 저장돼 있을 수
    # 있다. 읽기 경로가 MobileTemperatureRange validator로 500나지 않고 저장값을 그대로
    # 반환해야 한다(strict write / lenient read).
    repo, db = build_store_repo()
    db.settings_row = {
        "business_hours": None,
        "min_target_temp": Decimal("10.0"),  # 16 미만
        "max_target_temp": Decimal("40.0"),  # 30 초과
    }

    settings = repo.get_store_settings("store-1")

    assert settings is not None
    assert settings.temperature_range is not None
    # clamp 없이 저장값 그대로 보존
    assert settings.temperature_range.min_c == 10.0
    assert settings.temperature_range.max_c == 40.0


def test_get_store_settings_treats_infinite_stored_temps_as_no_policy():
    # 회귀: DB CHECK(min ≤ default ≤ max 순서만 검사)는 min=-inf/max=+inf를 통과시켜
    # 비유한 값이 저장될 수 있다. 이 값이 응답까지 새면 JSONResponse 직렬화에서
    # `Out of range float values are not JSON compliant`로 500이 난다.
    # repo 경계에서 정책 없음(None)으로 차단해 500이 나지 않아야 한다.
    repo, db = build_store_repo()
    db.settings_row = {
        "business_hours": None,
        "min_target_temp": Decimal("-Infinity"),
        "max_target_temp": Decimal("Infinity"),
    }

    settings = repo.get_store_settings("store-1")

    assert settings is not None
    # 비유한 값은 보존 의미가 없으므로 정책 없음으로 방어
    assert settings.temperature_range is None
    # 응답 직렬화 시 500 유발 안 함(JSON 호환 검증)
    import json as _json

    _json.dumps(settings.model_dump())


def test_get_store_settings_treats_nan_stored_temps_as_no_policy():
    # 회귀: NaN은 CHECK(비교 false)가 막지만 방어 일관성을 위해 repo에서도 차단한다.
    repo, db = build_store_repo()
    db.settings_row = {
        "business_hours": None,
        "min_target_temp": Decimal("NaN"),
        "max_target_temp": Decimal("NaN"),
    }

    settings = repo.get_store_settings("store-1")

    assert settings is not None
    assert settings.temperature_range is None
    import json as _json

    _json.dumps(settings.model_dump())


def test_mobile_temperature_range_helper_blocks_nonfinite_preserves_finite():
    # 헬퍼는 두 read 경로(get_store_settings·update RETURNING)가 공유한다.
    # finite 범위 밖 값은 보존, 비유한 값은 None.
    assert (
        PostgresStoreRepository._mobile_temperature_range_or_none(
            Decimal("10.0"),
            Decimal("40.0"),
            context="test",
        ).min_c
        == 10.0
    )
    assert (
        PostgresStoreRepository._mobile_temperature_range_or_none(
            Decimal("Infinity"),
            Decimal("27.0"),
            context="test",
        )
        is None
    )
    assert (
        PostgresStoreRepository._mobile_temperature_range_or_none(
            Decimal("24.0"),
            Decimal("-Infinity"),
            context="test",
        )
        is None
    )
    assert (
        PostgresStoreRepository._mobile_temperature_range_or_none(
            None,
            Decimal("27.0"),
            context="test",
        )
        is None
    )
