from __future__ import annotations

from decimal import Decimal
from typing import Any

from sqlalchemy.dialects import postgresql

from app.core.adapters.outbound.persistence.postgres_store_repository import PostgresStoreRepository


class FakeResult:
    def __init__(self, row: dict[str, Any] | None):
        self._row = row

    def mappings(self) -> "FakeResult":
        return self

    def first(self) -> dict[str, Any] | None:
        return self._row


class FakeSession:
    def __init__(self, factory: "FakeSessionFactory"):
        self.factory = factory

    def execute(self, statement, params: dict[str, Any] | None = None) -> FakeResult:
        self.factory.calls.append((str(statement), params or {}))
        # ORM 전환(raw text() → Core select()/update()) 후 리터럴 값·바인드파라미터
        # 이름은 execute()의 params 인자로 넘어오지 않고 statement 자체에 실린다.
        # 구조·바인드값 검증을 위해 statement 객체도 그대로 보관한다.
        self.factory.statements.append(statement)
        return FakeResult(self.factory.row)

    def commit(self) -> None:
        self.factory.commits += 1

    def __enter__(self) -> "FakeSession":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        return None


class FakeSessionFactory:
    """sessionmaker 대역 — 모든 execute가 같은 row를 돌려주고 호출/커밋을 기록한다."""

    def __init__(self, row: dict[str, Any] | None):
        self.row = row
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.statements: list[Any] = []
        self.commits = 0

    def __call__(self) -> FakeSession:
        return FakeSession(self)


def build_repo(row: dict[str, Any] | None):
    session_factory = FakeSessionFactory(row)
    return PostgresStoreRepository(session_factory), session_factory


def _joined(session_factory: FakeSessionFactory) -> str:
    return "\n".join(sql.lower() for sql, _ in session_factory.calls)


def _pg_sql(statement) -> str:
    """Core statement를 postgresql 방언으로 컴파일한 SQL 문자열(소문자).

    ORM 전환 후 raw `text()`가 사라져 named bindparam(예: `:min_c`)이 컬럼명 기반의
    자동 생성 이름(`:min_target_temp`)으로 바뀐다. 방언 컴파일로 실제 발행 SQL 구조를
    검증한다 — 값 자체는 `_pg_params`로 확인한다.
    """
    return str(statement.compile(dialect=postgresql.dialect())).lower()


def _pg_params(statement) -> dict[str, Any]:
    """Core statement의 바인드 파라미터 딕셔너리(postgresql 컴파일 기준).

    자동 생성 파라미터 이름(`store_id_1`, `greatest_1` 등)은 SQLAlchemy 버전에 따라
    달라질 수 있어, 이름이 아니라 값(.values())으로 존재를 확인한다.
    """
    return dict(statement.compile(dialect=postgresql.dialect()).params)


def test_get_store_settings_returns_temperature_range_from_active_policy():
    repo, session_factory = build_repo(
        {
            "business_hours": {"weekly": {}, "overrides": []},
            "min_target_temp": Decimal("24.0"),
            "max_target_temp": Decimal("27.0"),
        },
    )

    settings = repo.get_store_settings("store-1")

    assert settings is not None
    assert settings.temperature_range.min_c == 24.0
    assert settings.temperature_range.max_c == 27.0
    joined = _joined(session_factory)
    assert "control_policies" in joined
    assert "min_target_temp" in joined
    assert "aircon_id is null" in joined
    # ORM 전환 후 status 필터는 리터럴이 아니라 bindparam(:status_1)으로 컴파일된다
    # (구 raw text()의 인라인 리터럴과 다름) — 방언 컴파일 SQL로 필터 존재를,
    # 바인드 값으로 'ACTIVE'가 실제 실렸는지를 확인한다.
    stmt = session_factory.statements[0]
    pg_sql = _pg_sql(stmt)
    assert "control_policies.status = " in pg_sql
    assert "ACTIVE" in _pg_params(stmt).values()


def test_get_store_settings_falls_back_to_business_hours_without_policy():
    # Store exists (row present) but no active control policy -> temp cols null.
    repo, _session_factory = build_repo(
        {
            "business_hours": {"weekly": {}, "overrides": []},
            "min_target_temp": None,
            "max_target_temp": None,
        },
    )

    settings = repo.get_store_settings("store-1")

    assert settings is not None
    assert settings.temperature_range is None
    assert settings.business_hours == {"weekly": {}, "overrides": []}


def test_get_store_settings_returns_none_when_store_missing():
    repo, _session_factory = build_repo(None)

    assert repo.get_store_settings("store-1") is None


def test_update_store_temperature_range_updates_policy_with_default_clamp():
    repo, session_factory = build_repo(
        {"min_target_temp": Decimal("24.0"), "max_target_temp": Decimal("27.0")},
    )

    result = repo.update_store_temperature_range("store-1", 24.0, 27.0)

    assert result is not None
    assert result.min_c == 24.0
    assert result.max_c == 27.0

    update_stmt = next(
        stmt for stmt in session_factory.statements if "update control_policies" in str(stmt).lower()
    )
    low = _pg_sql(update_stmt)
    # ORM 전환 후 바인드파라미터 이름·플레이스홀더 문법(postgresql=%(name)s)은 구 raw
    # text()의 :min_c/:max_c와 다르다 — SET 대상 컬럼과 클램프 수식 구조(greatest(min,
    # least(default, max)))는 방언 컴파일 SQL로, 실제 바인딩 값은 params로 확인한다.
    assert "set min_target_temp=" in low
    assert "max_target_temp=" in low
    assert "default_target_temp=greatest(" in low.replace(" ", "")
    assert "least(control_policies.default_target_temp," in low
    assert "aircon_id is null" in low
    assert "control_policies.status = " in low
    # settings_update_events table was removed; must not be referenced anymore.
    assert "settings_update_events" not in low

    params = _pg_params(update_stmt)
    assert 24.0 in params.values()
    assert 27.0 in params.values()
    assert "store-1" in params.values()
    assert "ACTIVE" in params.values()
    # 쓰기 경로는 명시 커밋으로 닫힌다 — 커밋이 빠지면 UPDATE가 롤백된다.
    assert session_factory.commits == 1


def test_update_store_temperature_range_returns_none_when_policy_missing():
    repo, session_factory = build_repo(None)

    assert repo.update_store_temperature_range("store-1", 24.0, 27.0) is None
    joined = _joined(session_factory)
    assert "update control_policies" in joined
    assert "insert into control_policies" not in joined


def test_update_store_business_hours_does_not_filter_by_store_status():
    business_hours = {"weekly": {}, "overrides": []}
    repo, session_factory = build_repo({"business_hours": business_hours})

    result = repo.update_store_business_hours("store-1", business_hours)

    assert result == business_hours
    update_stmt = next(stmt for stmt in session_factory.statements if "update stores" in str(stmt).lower())
    low = _pg_sql(update_stmt)
    assert "status" not in low

    # ORM 전환 후 바인드파라미터 이름은 자동 생성(id_1 등)이라 구 raw text()의
    # :store_id와 다르다 — 값으로 존재를 확인한다.
    params = _pg_params(update_stmt)
    assert "store-1" in params.values()
    assert business_hours in params.values()
    assert session_factory.commits == 1
