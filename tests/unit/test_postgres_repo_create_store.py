from __future__ import annotations

from typing import Any

from app.core.adapters.outbound.persistence.postgres_store_repository import PostgresStoreRepository


class FakeSession:
    def __init__(self, factory: "FakeSessionFactory"):
        self.factory = factory

    def execute(self, statement, params: dict[str, Any] | None = None):
        self.factory.calls.append((str(statement), params or {}))

    def commit(self) -> None:
        self.factory.commits += 1

    def __enter__(self) -> "FakeSession":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        return None


class FakeSessionFactory:
    """sessionmaker 대역 — 실행된 statement/params와 커밋 횟수를 기록한다."""

    def __init__(self):
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.commits = 0

    def __call__(self) -> FakeSession:
        return FakeSession(self)


def test_create_store_creates_default_store_level_control_policy(monkeypatch):
    session_factory = FakeSessionFactory()
    store_id = "019700ff-0000-7000-8000-00000000c001"
    policy_id = "019700ff-0000-7000-8000-00000000c002"
    ids = iter([store_id, policy_id])

    monkeypatch.setattr(
        "app.core.adapters.outbound.persistence.postgres_store_repository.uuid7",
        lambda: next(ids),
    )

    result = PostgresStoreRepository(session_factory).create_store(
        name="카페 서늘",
        store_type="CAFE",
        address="서울시 강남구",
    )

    assert result == store_id
    joined = "\n".join(sql.lower() for sql, _ in session_factory.calls)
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
    policy_params = session_factory.calls[1][1]
    assert policy_params["id"] == policy_id
    assert policy_params["store_id"] == store_id
    # 매장 INSERT와 정책 INSERT는 한 세션에서 한 번만 커밋된다(정책 없는 매장이 남지 않는다).
    assert session_factory.commits == 1
