from __future__ import annotations

from typing import Any

from sqlalchemy.dialects import postgresql

from app.core.adapters.outbound.persistence.postgres_device_command_repository import (
    PostgresDeviceCommandRepository,
)
from app.core.adapters.outbound.persistence.postgres_insights_repository import PostgresInsightsRepository
from app.core.adapters.outbound.persistence.postgres_store_repository import PostgresStoreRepository


def _pg_literal_sql(statement) -> str:
    """Core statement를 postgresql 방언 + 리터럴 바인딩으로 컴파일한 SQL 문자열.

    ORM 전환 후 `func.make_interval(...)`에 실리는 임계값(threshold)은 익명
    바인드파라미터(:param_N)로 컴파일돼 이름으로 구분할 수 없다. literal_binds=True로
    재컴파일해 실제 값이 SQL 문자열에 그대로 드러나게 한다.
    """
    return str(statement.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))


class FakeResult:
    def __init__(self, rows=None):
        self.rows = rows or []

    def mappings(self):
        return self

    def all(self):
        return self.rows

    def first(self):
        return self.rows[0] if self.rows else None

    def scalar_one(self):
        return True


class FakeExecutor:
    """engine.connect()/begin() 과 session_factory() 양쪽이 여는 컨텍스트의 대역."""

    def __init__(self, db: "FakeDb"):
        self.db = db

    def execute(self, statement, params: dict[str, Any] | None = None):
        self.db.calls.append((str(statement), params or {}))
        # 구조·바인드값 검증(예: threshold 리터럴)을 위해 statement 객체 자체도 보관 —
        # str(statement)만으로는 리터럴 값이 :param_N 뒤에 숨는다.
        self.db.statements.append(statement)
        if self.db.results:
            return self.db.results.pop(0)
        return FakeResult()

    def commit(self):
        self.db.commits += 1

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return None


class FakeDb:
    """엔진(connect/begin)과 sessionmaker(호출) 양쪽 대역 — 실행 기록을 공유한다."""

    def __init__(self, results=None):
        self.calls = []
        self.statements: list[Any] = []
        self.commits = 0
        # execute 순서대로 소비되는 결과 큐 — 비면 빈 FakeResult 반환
        self.results = list(results or [])

    def connect(self):
        return FakeExecutor(self)

    def begin(self):
        return FakeExecutor(self)

    def __call__(self):
        return FakeExecutor(self)


def build_repo():
    db = FakeDb()
    return PostgresDeviceCommandRepository(db), db


def build_insights_repo():
    db = FakeDb()
    return PostgresInsightsRepository(db), db


def test_dashboard_can_mark_manual_device_command_sent():
    """postgres_device_command_repository.py가 raw text()에서 Core update()로 전환된 뒤의
    검증 방식 — `.values(status=..., payload=func.jsonb_set(...))`는 값이 이미 statement에
    바인딩돼 있어(구 raw text()처럼 execute() 2번째 인자 params dict로 넘어오지 않는다),
    FakeDb의 `params` 캡처 대신 statement 자체를 잡아 `.compile().params`로 실제 바인딩된
    값을 확인한다(test_postgres_device_repository_upsert_sql.py와 같은 계열의 SQL 텍스트
    검증 — 이 파일의 다른 테스트가 쓰는 FakeExecutor는 그대로 둔다)."""

    class _CapturingConn:
        def __init__(self):
            self.statement = None

        def execute(self, statement, params=None):
            self.statement = statement
            return FakeResult()

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, traceback):
            return None

    class _CapturingEngine:
        def __init__(self):
            self.conn = _CapturingConn()

        def begin(self):
            return self.conn

        def connect(self):
            return self.conn

    engine = _CapturingEngine()
    repo = PostgresDeviceCommandRepository(engine)

    repo.mark_dashboard_device_command_sent("device-command-1", 41)

    statement = engine.conn.statement
    lowered = str(statement).lower()
    assert "update device_commands" in lowered
    assert "jsonb_set" in lowered
    assert "to_jsonb" in lowered
    assert "sent_at=now()" in lowered.replace(" ", "")

    bound_values = list(statement.compile().params.values())
    assert "SENT" in bound_values
    assert "device-command-1" in bound_values
    assert 41 in bound_values
    assert "mqtt_cmd_id" in bound_values  # jsonb_set 경로 인자 '{mqtt_cmd_id}'
    assert True in bound_values  # jsonb_set create_missing 플래그


def test_savings_estimate_query_deduplicates_decisions_before_summing():
    """postgres_insights_repository.py가 raw text()에서 Core select()로 전환된 뒤의
    검증 방식 — `DISTINCT ON`은 postgresql 방언에서만 렌더링되고 기본(제네릭) 방언에선
    조용히 삭제된다(SADeprecationWarning). 이 파일의 다른 테스트가 쓰는 FakeExecutor/
    FakeDb는 그대로 두고, 이 테스트만 로컬 캡처로 statement를 postgresql 방언
    재컴파일해 확인한다(위 test_dashboard_can_mark_manual_device_command_sent와 같은 계열)."""
    from sqlalchemy.dialects import postgresql

    class _CapturingResult:
        def __init__(self, value=None):
            self._value = value

        def scalar_one(self):
            return self._value

        def mappings(self):
            return self

        def all(self):
            return []

    class _CapturingSession:
        def __init__(self, statements: list):
            self._statements = statements
            self._call_count = 0

        def execute(self, statement, params=None):
            self._statements.append(statement)
            self._call_count += 1
            # 호출 순서: ① store_exists(참이어야 이후 진행) ② active_ac_count ③ 후보 rows
            if self._call_count == 1:
                return _CapturingResult(True)
            if self._call_count == 2:
                return _CapturingResult(0)
            return _CapturingResult()

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, traceback):
            return None

    statements: list = []
    repo = PostgresInsightsRepository(lambda: _CapturingSession(statements))

    repo.get_dashboard_savings_estimate_inputs("store-1", "today")

    rows_stmt = statements[-1]
    pg_sql = str(rows_stmt.compile(dialect=postgresql.dialect())).lower()
    assert "distinct on (control_decisions.id)" in pg_sql


def test_store_summaries_use_hub_threshold_for_hub_and_node_threshold_for_node():
    """허브 online 카운트는 heartbeat 기준 허브 임계, 노드는 센서 리포트 기준 임계를 쓴다.

    허브 heartbeat(hub_status)는 5분 주기라 노드 임계(90초)를 허브에 쓰면
    heartbeat-only 허브가 대시보드 요약에서 상시 offline으로 집계된다.
    """
    db = FakeDb()
    repo = PostgresStoreRepository(
        db,
        device_offline_threshold_seconds=90,
        hub_offline_threshold_seconds=900,
    )

    repo.list_store_summaries()

    # ORM 전환 후 threshold는 named bindparam이 아니라 func.make_interval(...)에 실린
    # 익명 리터럴이라(구 raw text()의 :hub_offline_threshold/:offline_threshold 이름이
    # 없다), postgresql 리터럴 컴파일로 실제 값을 확인한다. hub 집계 FILTER와 node
    # 집계 FILTER를 텍스트로 분리해 서로 값이 섞이지 않았는지(허브엔 900만, 노드엔
    # 90만) 검증한다.
    sql = _pg_literal_sql(db.statements[0])
    hub_clause_end = sql.index("AS online_hub_count")
    hub_clause = sql[:hub_clause_end]
    node_clause_start = sql.index("nodes.status = 'ONLINE'")
    node_clause_end = sql.index("AS online_node_count")
    node_clause = sql[node_clause_start:node_clause_end]

    assert "make_interval(0, 0, 0, 0, 0, 0, 900)" in hub_clause
    assert "make_interval(0, 0, 0, 0, 0, 0, 90)" in node_clause
    assert "make_interval(0, 0, 0, 0, 0, 0, 90)" not in hub_clause
    assert "make_interval(0, 0, 0, 0, 0, 0, 900)" not in node_clause


def test_store_detail_uses_hub_threshold_for_hub_case_and_node_threshold_for_node():
    """매장 상세도 목록과 동일 — 허브 status CASE는 heartbeat 기준 허브 임계,
    노드 status CASE는 센서 리포트 기준 노드 임계를 각자 바인딩해야 한다.

    허브 CASE가 노드 임계(90초)를 쓰면 heartbeat-only 허브(5분 주기)가
    상세 화면에서 상시 OFFLINE으로 표시된다.
    """
    store_row = {
        "id": "store-1",
        "name": "매장",
        "address": "주소",
        "region": "지역",
        "store_type": "CAFE",
        "status": "ACTIVE",
    }
    # 첫 execute(매장 조회)만 row 반환 — 이후 쿼리는 빈 결과로 충분
    db = FakeDb(results=[FakeResult([store_row])])
    repo = PostgresStoreRepository(
        db,
        device_offline_threshold_seconds=90,
        hub_offline_threshold_seconds=900,
    )

    detail = repo.get_store_detail("store-1")

    assert detail is not None
    # ORM 전환 후 threshold는 CASE WHEN 안의 func.make_interval(...) 리터럴이라
    # (구 raw text()의 :hub_offline_threshold/:offline_threshold 이름이 없다),
    # postgresql 리터럴 컴파일로 각 statement의 실제 값을 확인한다.
    hub_idx = next(i for i, (sql, _params) in enumerate(db.calls) if "from hubs" in sql.lower())
    node_idx = next(i for i, (sql, _params) in enumerate(db.calls) if "from nodes" in sql.lower())
    hub_sql = _pg_literal_sql(db.statements[hub_idx])
    node_sql = _pg_literal_sql(db.statements[node_idx])

    # 허브 CASE는 허브 임계(900)만 사용 (노드 임계 혼입 금지)
    assert "make_interval(0, 0, 0, 0, 0, 0, 900)" in hub_sql
    assert "make_interval(0, 0, 0, 0, 0, 0, 90)" not in hub_sql

    # 노드 CASE는 노드 임계(90)만 사용
    assert "make_interval(0, 0, 0, 0, 0, 0, 90)" in node_sql
    assert "make_interval(0, 0, 0, 0, 0, 0, 900)" not in node_sql
