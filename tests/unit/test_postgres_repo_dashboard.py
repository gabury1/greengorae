from __future__ import annotations

from typing import Any

from app.core.adapters.outbound.persistence.postgres_insights_repository import PostgresInsightsRepository
from app.core.adapters.outbound.persistence.postgres_repo import PostgresRepository
from app.core.adapters.outbound.persistence.postgres_store_repository import PostgresStoreRepository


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
        self.commits = 0
        # execute 순서대로 소비되는 결과 큐 — 비면 빈 FakeResult 반환
        self.results = list(results or [])

    def connect(self):
        return FakeExecutor(self)

    def begin(self):
        return FakeExecutor(self)

    def __call__(self):
        return FakeExecutor(self)


def build_repo(monkeypatch):
    db = FakeDb()
    monkeypatch.setattr(
        "app.core.adapters.outbound.persistence.postgres_repo.create_engine", lambda *args, **kwargs: db
    )
    return PostgresRepository("postgresql://tempio"), db


def build_insights_repo():
    db = FakeDb()
    return PostgresInsightsRepository(db), db


def test_dashboard_can_mark_manual_device_command_sent(monkeypatch):
    repo, db = build_repo(monkeypatch)

    repo.mark_dashboard_device_command_sent("device-command-1", 41)

    sql, params = db.calls[0]
    lowered = sql.lower()
    assert "update device_commands" in lowered
    assert "set status = 'sent'" in lowered
    assert "sent_at = now()" in lowered
    assert "payload = jsonb_set" in lowered
    assert params == {"command_id": "device-command-1", "mqtt_cmd_id": 41}


def test_savings_estimate_query_deduplicates_decisions_before_summing():
    repo, db = build_insights_repo()

    repo.get_dashboard_savings_estimate_inputs("store-1", "today")

    joined_sql = "\n".join(sql.lower() for sql, _ in db.calls)
    assert "distinct on (cd.id)" in joined_sql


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

    sql, params = db.calls[0]
    assert ":hub_offline_threshold" in sql
    assert ":offline_threshold" in sql
    assert params["hub_offline_threshold"] == 900
    assert params["offline_threshold"] == 90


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
    hub_sql, hub_params = next((sql, params) for sql, params in db.calls if "from hubs" in sql.lower())
    node_sql, node_params = next((sql, params) for sql, params in db.calls if "from nodes" in sql.lower())

    # 허브 CASE는 허브 임계만 사용 (노드 임계 혼입 금지)
    assert ":hub_offline_threshold" in hub_sql
    assert ":offline_threshold" not in hub_sql
    assert hub_params["hub_offline_threshold"] == 900

    # 노드 CASE는 노드 임계만 사용
    assert ":offline_threshold" in node_sql
    assert ":hub_offline_threshold" not in node_sql
    assert node_params["offline_threshold"] == 90
