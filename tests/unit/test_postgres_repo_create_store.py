from __future__ import annotations

from decimal import Decimal
from typing import Any

from app.core.adapters.outbound.persistence.postgres_store_repository import PostgresStoreRepository


class FakeSession:
    def __init__(self, factory: "FakeSessionFactory"):
        self.factory = factory

    def execute(self, statement, params: dict[str, Any] | None = None):
        self.factory.calls.append((str(statement), params or {}))
        # ORM 전환(raw text() → Core insert().values()) 후 리터럴 값은 execute()의
        # params 인자로 넘어오지 않고 statement 자체에 바인딩된다. 구조·바인드값
        # 검증을 위해 statement 객체도 그대로 보관한다(문자열만으로는 :id 같은
        # 플레이스홀더만 보이고 실제 값이 안 보인다).
        self.factory.statements.append(statement)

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
        self.statements: list[Any] = []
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
    # 테이블/컬럼명은 리터럴로 컴파일되므로 str()만으로도 구조가 드러난다
    # (바뀌는 건 값뿐 — 값은 아래에서 compile().params로 확인한다).
    joined = "\n".join(sql.lower() for sql, _ in session_factory.calls)
    assert "insert into stores" in joined
    assert "insert into control_policies" in joined

    store_stmt, policy_stmt = session_factory.statements
    store_params = store_stmt.compile().params
    assert store_params["id"] == store_id
    assert store_params["name"] == "카페 서늘"
    assert store_params["address"] == "서울시 강남구"
    assert store_params["store_type"] == "CAFE"

    policy_params = policy_stmt.compile().params
    assert policy_params["id"] == policy_id
    assert policy_params["store_id"] == store_id
    # 매장 대표 정책(store-level) — aircon_id가 NULL이어야 매장 전체에 적용된다.
    assert policy_params["aircon_id"] is None
    assert policy_params["name"] == "Dashboard Default Policy"
    assert policy_params["mode"] == "AUTO_CONTROL"
    assert policy_params["status"] == "ACTIVE"
    assert policy_params["min_target_temp"] == Decimal("24.00")
    assert policy_params["max_target_temp"] == Decimal("26.00")
    assert policy_params["default_target_temp"] == Decimal("25.00")
    # 매장 INSERT와 정책 INSERT는 한 세션에서 한 번만 커밋된다(정책 없는 매장이 남지 않는다).
    assert session_factory.commits == 1
