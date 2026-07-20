from __future__ import annotations

from typing import Any

from app.core.adapters.outbound.persistence.postgres_repo import PostgresRepository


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


class FakeConnection:
    def __init__(self, engine: "FakeEngine"):
        self.engine = engine

    def execute(self, statement, params: dict[str, Any] | None = None):
        self.engine.calls.append((str(statement), params or {}))
        if self.engine.results:
            return self.engine.results.pop(0)
        return FakeResult()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return None


class FakeEngine:
    def __init__(self, results=None):
        self.calls = []
        # execute 순서대로 소비되는 결과 큐 — 비면 빈 FakeResult 반환
        self.results = list(results or [])

    def connect(self):
        return FakeConnection(self)

    def begin(self):
        return FakeConnection(self)


def build_repo(monkeypatch):
    engine = FakeEngine()
    monkeypatch.setattr("app.core.adapters.outbound.persistence.postgres_repo.create_engine", lambda *args, **kwargs: engine)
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


def test_store_summaries_use_hub_threshold_for_hub_and_node_threshold_for_node(monkeypatch):
    """허브 online 카운트는 heartbeat 기준 허브 임계, 노드는 센서 리포트 기준 임계를 쓴다.

    허브 heartbeat(hub_status)는 5분 주기라 노드 임계(90초)를 허브에 쓰면
    heartbeat-only 허브가 대시보드 요약에서 상시 offline으로 집계된다.
    """
    engine = FakeEngine()
    monkeypatch.setattr(
        "app.core.adapters.outbound.persistence.postgres_repo.create_engine",
        lambda *args, **kwargs: engine,
    )
    repo = PostgresRepository(
        "postgresql://tempio",
        device_offline_threshold_seconds=90,
        hub_offline_threshold_seconds=900,
    )

    repo.list_dashboard_store_summaries()

    sql, params = engine.calls[0]
    assert ":hub_offline_threshold" in sql
    assert ":offline_threshold" in sql
    assert params["hub_offline_threshold"] == 900
    assert params["offline_threshold"] == 90


def test_store_detail_uses_hub_threshold_for_hub_case_and_node_threshold_for_node(monkeypatch):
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
    engine = FakeEngine(results=[FakeResult([store_row])])
    monkeypatch.setattr(
        "app.core.adapters.outbound.persistence.postgres_repo.create_engine",
        lambda *args, **kwargs: engine,
    )
    repo = PostgresRepository(
        "postgresql://tempio",
        device_offline_threshold_seconds=90,
        hub_offline_threshold_seconds=900,
    )

    detail = repo.get_dashboard_store_detail("store-1")

    assert detail is not None
    hub_sql, hub_params = next(
        (sql, params) for sql, params in engine.calls if "from hubs" in sql.lower()
    )
    node_sql, node_params = next(
        (sql, params) for sql, params in engine.calls if "from nodes" in sql.lower()
    )

    # 허브 CASE는 허브 임계만 사용 (노드 임계 혼입 금지)
    assert ":hub_offline_threshold" in hub_sql
    assert ":offline_threshold" not in hub_sql
    assert hub_params["hub_offline_threshold"] == 900

    # 노드 CASE는 노드 임계만 사용
    assert ":offline_threshold" in node_sql
    assert ":hub_offline_threshold" not in node_sql
    assert node_params["offline_threshold"] == 90
