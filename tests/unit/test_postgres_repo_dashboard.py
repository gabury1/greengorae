from __future__ import annotations

from typing import Any

from app.core.adapters.outbound.postgres_repo import PostgresRepository


class FakeResult:
    def __init__(self, rows=None):
        self.rows = rows or []

    def mappings(self):
        return self

    def all(self):
        return self.rows

    def scalar_one(self):
        return True


class FakeConnection:
    def __init__(self, engine: "FakeEngine"):
        self.engine = engine

    def execute(self, statement, params: dict[str, Any] | None = None):
        self.engine.calls.append((str(statement), params or {}))
        return FakeResult()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return None


class FakeEngine:
    def __init__(self):
        self.calls = []

    def connect(self):
        return FakeConnection(self)

    def begin(self):
        return FakeConnection(self)


def build_repo(monkeypatch):
    engine = FakeEngine()
    monkeypatch.setattr("app.core.adapters.outbound.postgres_repo.create_engine", lambda *args, **kwargs: engine)
    return PostgresRepository("postgresql://tempio"), engine


def test_dashboard_can_mark_manual_device_command_sent(monkeypatch):
    repo, engine = build_repo(monkeypatch)

    repo.mark_dashboard_device_command_sent("device-command-1", 41)

    sql, params = engine.calls[0]
    lowered = sql.lower()
    assert "update device_commands" in lowered
    assert "set status = 'sent'" in lowered
    assert "sent_at = now()" in lowered
    assert "payload = jsonb_set" in lowered
    assert params == {"command_id": "device-command-1", "mqtt_cmd_id": 41}


def test_savings_estimate_query_deduplicates_decisions_before_summing(monkeypatch):
    repo, engine = build_repo(monkeypatch)

    repo.get_dashboard_savings_estimate_inputs("store-1", "today")

    joined_sql = "\n".join(sql.lower() for sql, _ in engine.calls)
    assert "distinct on (cd.id)" in joined_sql
