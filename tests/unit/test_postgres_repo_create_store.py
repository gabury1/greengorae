from __future__ import annotations

from typing import Any

from app.core.adapters.outbound.persistence.postgres_repo import PostgresRepository


class FakeConnection:
    def __init__(self, engine: "FakeEngine"):
        self.engine = engine

    def execute(self, statement, params: dict[str, Any] | None = None):
        self.engine.calls.append((str(statement), params or {}))

    def __enter__(self) -> "FakeConnection":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        return None


class FakeEngine:
    def __init__(self):
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def begin(self) -> FakeConnection:
        return FakeConnection(self)


def test_create_store_creates_default_store_level_control_policy(monkeypatch):
    engine = FakeEngine()
    store_id = "019700ff-0000-7000-8000-00000000c001"
    policy_id = "019700ff-0000-7000-8000-00000000c002"
    ids = iter([store_id, policy_id])

    monkeypatch.setattr(
        "app.core.adapters.outbound.persistence.postgres_repo.create_engine",
        lambda *args, **kwargs: engine,
    )
    monkeypatch.setattr("app.core.adapters.outbound.persistence.postgres_repo.uuid7", lambda: next(ids))

    result = PostgresRepository("postgresql://tempio").create_store(
        name="카페 서늘",
        store_type="CAFE",
        address="서울시 강남구",
    )

    assert result == store_id
    joined = "\n".join(sql.lower() for sql, _ in engine.calls)
    assert "insert into stores" in joined
    assert "insert into control_policies" in joined
    assert "aircon_id" in joined
    assert "null" in joined
    assert "'dashboard default policy'" in joined
    assert "'auto_control'" in joined
    assert "'active'" in joined
    assert "24.00" in joined
    assert "26.00" in joined
    assert "25.00" in joined
    policy_params = engine.calls[1][1]
    assert policy_params["id"] == policy_id
    assert policy_params["store_id"] == store_id
