from __future__ import annotations

from decimal import Decimal
from typing import Any

from app.core.adapters.outbound.persistence.postgres_repo import PostgresRepository


class FakeResult:
    def __init__(self, row: dict[str, Any] | None):
        self._row = row

    def mappings(self) -> "FakeResult":
        return self

    def first(self) -> dict[str, Any] | None:
        return self._row


class FakeConnection:
    def __init__(self, engine: "FakeEngine"):
        self.engine = engine

    def execute(self, statement, params: dict[str, Any] | None = None) -> FakeResult:
        self.engine.calls.append((str(statement), params or {}))
        return FakeResult(self.engine.row)

    def __enter__(self) -> "FakeConnection":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        return None


class FakeEngine:
    def __init__(self, row: dict[str, Any] | None):
        self.row = row
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def begin(self) -> FakeConnection:
        return FakeConnection(self)

    def connect(self) -> FakeConnection:
        return FakeConnection(self)


def build_repo(monkeypatch, row: dict[str, Any] | None):
    engine = FakeEngine(row)
    monkeypatch.setattr(
        "app.core.adapters.outbound.persistence.postgres_repo.create_engine",
        lambda *args, **kwargs: engine,
    )
    return PostgresRepository("postgresql://tempio"), engine


def _joined(engine: FakeEngine) -> str:
    return "\n".join(sql.lower() for sql, _ in engine.calls)


def test_get_mobile_settings_returns_temperature_range_from_active_policy(monkeypatch):
    repo, engine = build_repo(
        monkeypatch,
        {
            "business_hours": {"weekly": {}, "overrides": []},
            "min_target_temp": Decimal("24.0"),
            "max_target_temp": Decimal("27.0"),
        },
    )

    settings = repo.get_mobile_settings("store-1")

    assert settings is not None
    assert settings.temperature_range.min_c == 24.0
    assert settings.temperature_range.max_c == 27.0
    joined = _joined(engine)
    assert "control_policies" in joined
    assert "min_target_temp" in joined
    assert "aircon_id is null" in joined
    assert "status = 'active'" in joined


def test_get_mobile_settings_falls_back_to_business_hours_without_policy(monkeypatch):
    # Store exists (row present) but no active control policy -> temp cols null.
    repo, engine = build_repo(
        monkeypatch,
        {
            "business_hours": {"weekly": {}, "overrides": []},
            "min_target_temp": None,
            "max_target_temp": None,
        },
    )

    settings = repo.get_mobile_settings("store-1")

    assert settings is not None
    assert settings.temperature_range is None
    assert settings.business_hours == {"weekly": {}, "overrides": []}


def test_get_mobile_settings_returns_none_when_store_missing(monkeypatch):
    repo, engine = build_repo(monkeypatch, None)

    assert repo.get_mobile_settings("store-1") is None


def test_update_mobile_temperature_range_updates_policy_with_default_clamp(monkeypatch):
    repo, engine = build_repo(
        monkeypatch,
        {"min_target_temp": Decimal("24.0"), "max_target_temp": Decimal("27.0")},
    )

    result = repo.update_mobile_temperature_range("store-1", 24.0, 27.0)

    assert result is not None
    assert result.min_c == 24.0
    assert result.max_c == 27.0

    update_sql, params = next(
        (sql, p) for sql, p in engine.calls if "update control_policies" in sql.lower()
    )
    low = update_sql.lower()
    assert "min_target_temp = :min_c" in low
    assert "max_target_temp = :max_c" in low
    assert "default_target_temp = greatest(:min_c, least(default_target_temp, :max_c))" in low
    assert "aircon_id is null" in low
    assert "status = 'active'" in low
    # settings_update_events table was removed; must not be referenced anymore.
    assert "settings_update_events" not in low
    assert params["min_c"] == 24.0
    assert params["max_c"] == 27.0
    assert params["store_id"] == "store-1"


def test_update_mobile_temperature_range_returns_none_when_policy_missing(monkeypatch):
    repo, engine = build_repo(monkeypatch, None)

    assert repo.update_mobile_temperature_range("store-1", 24.0, 27.0) is None
    joined = _joined(engine)
    assert "update control_policies" in joined
    assert "insert into control_policies" not in joined


def test_update_mobile_business_hours_does_not_filter_by_store_status(monkeypatch):
    business_hours = {"weekly": {}, "overrides": []}
    repo, engine = build_repo(monkeypatch, {"business_hours": business_hours})

    result = repo.update_mobile_business_hours("store-1", business_hours)

    assert result == business_hours
    update_sql, params = next(
        (sql, p) for sql, p in engine.calls if "update stores" in sql.lower()
    )
    low = update_sql.lower()
    assert "status" not in low
    assert params["store_id"] == "store-1"
    assert params["business_hours"] == business_hours
