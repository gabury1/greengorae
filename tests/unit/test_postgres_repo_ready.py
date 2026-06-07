from __future__ import annotations

from typing import Any

from app.core.adapters.outbound.postgres_repo import PostgresRepository


class FakeScalarResult:
    def all(self) -> list[str]:
        return []


class FakeResult:
    def scalars(self) -> FakeScalarResult:
        return FakeScalarResult()


class FakeConnection:
    def __init__(self, engine: "FakeEngine"):
        self.engine = engine

    def execute(self, statement, params: dict[str, Any] | None = None) -> FakeResult:
        self.engine.sql = str(statement)
        return FakeResult()

    def __enter__(self) -> "FakeConnection":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        return None


class FakeEngine:
    def __init__(self):
        self.sql = ""

    def connect(self) -> FakeConnection:
        return FakeConnection(self)


def test_verify_ready_checks_all_tables_required_by_wired_api_surfaces(monkeypatch):
    engine = FakeEngine()
    monkeypatch.setattr("app.core.adapters.outbound.postgres_repo.create_engine", lambda *args, **kwargs: engine)
    repo = PostgresRepository("postgresql://tempio")

    repo.verify_ready()

    required_tables = [
        "public.members",
        "public.stores",
        "public.memberships",
        "public.store_invitations",
        "public.refresh_tokens",
        "public.aircons",
        "public.hubs",
        "public.nodes",
        "public.sensor_readings",
        "public.control_policies",
        "public.comfort_feedback",
        "public.dashboard_ac_control_requests",
        "public.control_decisions",
        "public.device_commands",
        "public.settings_update_events",
        "runtime.sensor_reports",
        "runtime.command_logs",
    ]
    for table_name in required_tables:
        assert table_name in engine.sql
