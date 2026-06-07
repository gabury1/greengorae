from __future__ import annotations

from decimal import Decimal
from typing import Any

from app.core.adapters.outbound.postgres_repo import PostgresRepository


class FakeResult:
    def __init__(self, row: dict[str, Any] | None = None, rows: list[dict[str, Any]] | None = None):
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


class FakeConnection:
    def __init__(self, engine: "FakeEngine"):
        self.engine = engine

    def execute(self, statement, params: dict[str, Any] | None = None) -> FakeResult:
        sql = str(statement)
        self.engine.calls.append((sql, params or {}))
        lowered = sql.lower()
        if "returning min_target_temp, max_target_temp" in lowered:
            return FakeResult({"min_target_temp": Decimal("24.0"), "max_target_temp": Decimal("27.0")})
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

    def __enter__(self) -> "FakeConnection":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        return None


class FakeEngine:
    def __init__(self):
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def begin(self) -> FakeConnection:
        return FakeConnection(self)

    def connect(self) -> FakeConnection:
        return FakeConnection(self)


def build_repo(monkeypatch):
    engine = FakeEngine()
    monkeypatch.setattr("app.core.adapters.outbound.postgres_repo.create_engine", lambda *args, **kwargs: engine)
    return PostgresRepository("postgresql://tempio"), engine


def test_temperature_range_update_records_settings_update_event(monkeypatch):
    repo, engine = build_repo(monkeypatch)

    result = repo.update_mobile_temperature_range("store-1", 24.0, 27.0)

    assert result is not None
    joined_sql = "\n".join(sql.lower() for sql, _ in engine.calls)
    assert "insert into settings_update_events" in joined_sql
    assert "target_temperature_updated" in joined_sql
    assert any(params.get("min_c") == 24.0 for _, params in engine.calls)
    assert any(params.get("max_c") == 27.0 for _, params in engine.calls)


def test_recent_event_sources_query_includes_settings_update_events_and_is_bounded(monkeypatch):
    repo, engine = build_repo(monkeypatch)

    repo.list_mobile_recent_event_sources("store-1")

    joined_sql = "\n".join(sql.lower() for sql, _ in engine.calls)
    assert "from settings_update_events" in joined_sql
    assert "order by created_at desc" in joined_sql
    assert "limit :limit" in joined_sql


def test_mobile_home_snapshot_queries_recent_pause_and_savings_inputs(monkeypatch):
    repo, engine = build_repo(monkeypatch)

    snapshot = repo.get_mobile_home_snapshot("store-1")

    assert snapshot is not None
    assert snapshot.rated_power_kw == 3.2
    assert snapshot.avoided_runtime_min == 20
    joined_sql = "\n".join(sql.lower() for sql, _ in engine.calls)
    assert "cf.created_at >= now() - interval '30 minutes'" in joined_sql
    assert "control_decisions" in joined_sql
    assert "reasoning->>'avoided_runtime_min'" in joined_sql
    assert "null::numeric as rated_power_kw" not in joined_sql
    assert "null::integer as avoided_runtime_min" not in joined_sql
