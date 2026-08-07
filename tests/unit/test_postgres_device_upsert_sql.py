"""허브·노드 announce INSERT 분기의 last_seen_at 세팅 SQL 텍스트 검증.

ON CONFLICT(UPDATE) 분기는 last_seen_at = now()로 갱신하지만, INSERT 컬럼
목록에 last_seen_at이 빠지면 미등록 장비의 **첫** heartbeat/리포트가
last_seen_at=NULL인 ONLINE 행을 만든다 (두 번째 수신부터야 채워짐).
Fake repository는 upsert 시 last_seen_at을 항상 세팅해서 단위테스트가
이 미스매치를 잡지 못하므로, 여기서는 발행되는 SQL 텍스트를 직접 검증한다
(test_postgres_repo_dashboard.py의 SQL 검증 스타일).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from app.core.adapters.outbound.persistence.repositories.postgres_hub_repository import PostgresHubRepository
from app.core.adapters.outbound.persistence.repositories.postgres_node_repository import PostgresNodeRepository
from app.core.domain.models.device.enums.device_status import DeviceStatus
from app.core.domain.models.device.enums.node_type import NodeType
from app.core.domain.models.device.hub import Hub
from app.core.domain.models.device.node import Node


_NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _hub_row() -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    return {
        "id": uuid4(),
        "store_id": None,
        "name": "허브",
        "mac_address": "AA:BB:CC:DD:EE:00",
        "firmware_version": "1.0.0",
        "ip_address": None,
        "status": "ONLINE",
        "node_count": 0,
        "last_seen_at": now,
        "created_at": now,
        "updated_at": now,
    }


def _node_row() -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    return {
        "id": uuid4(),
        "aircon_id": None,
        "hub_id": uuid4(),
        "name": None,
        "mac_address": "AA:BB:CC:DD:EE:01",
        "node_type": "SENSOR_NODE",
        "firmware_version": "1.0.0",
        "install_location": None,
        "install_note": None,
        "setpoint_offset": 0.0,
        "status": "ONLINE",
        "last_seen_at": now,
        "created_at": now,
        "updated_at": now,
    }


class FakeResult:
    def __init__(self, rows):
        self.rows = rows

    def mappings(self):
        return self

    def first(self):
        return self.rows[0] if self.rows else None

    def scalar_one(self):
        # announce의 node_count 별도 count 조회 대역 — 텍스트 검증엔 불필요해 0.
        return 0


class FakeSession:
    def __init__(self, factory: "FakeSessionFactory"):
        self.factory = factory

    def execute(self, statement, params: dict[str, Any] | None = None):
        self.factory.calls.append((str(statement), params or {}))
        return FakeResult(self.factory.rows)

    def commit(self):
        return None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return None


class FakeSessionFactory:
    """`sessionmaker()` 대역 — 발행된 (sql, params)를 factory에 기록한다."""

    def __init__(self, rows):
        self.rows = rows
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def __call__(self):
        return FakeSession(self)


def _split_top_level(segment: str) -> list[str]:
    """괄호 중첩(gen_random_uuid(), now())을 존중하며 최상위 콤마로 분리."""
    parts: list[str] = []
    depth = 0
    current = ""
    for ch in segment:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append(current.strip())
            current = ""
        else:
            current += ch
    parts.append(current.strip())
    return parts


def _paren_group(sql: str, marker: str) -> str:
    """marker 바로 뒤에 오는 괄호 그룹 내용을 괄호 짝 맞춰 추출."""
    start = sql.index(marker) + len(marker)
    while sql[start] != "(":
        start += 1
    depth = 0
    for i in range(start, len(sql)):
        if sql[i] == "(":
            depth += 1
        elif sql[i] == ")":
            depth -= 1
            if depth == 0:
                return sql[start + 1 : i]
    raise AssertionError(f"unbalanced parentheses after {marker!r}")


def _insert_columns_and_values(sql: str, table: str) -> tuple[list[str], list[str]]:
    lowered = " ".join(sql.lower().split())
    columns = _split_top_level(_paren_group(lowered, f"insert into {table}"))
    values = _split_top_level(_paren_group(lowered, "values"))
    return columns, values


def test_announce_insert_sets_last_seen_at():
    """미등록 허브의 첫 heartbeat도 last_seen_at=now()로 INSERT돼야 한다.

    빠지면 첫 행이 last_seen_at=NULL인 ONLINE으로 생성되고, created_at
    폴백이 없는 소비처에서는 즉시 오프라인 오판정 여지가 생긴다.
    """
    engine = FakeSessionFactory([_hub_row()])
    repo = PostgresHubRepository(engine)

    repo.announce(Hub.provision(mac_address="AA:BB:CC:DD:EE:00", now=_NOW))

    sql, _params = engine.calls[0]
    columns, values = _insert_columns_and_values(sql, "hubs")
    assert "last_seen_at" in columns
    assert len(columns) == len(values)
    assert values[columns.index("last_seen_at")] == "now()"


def test_upsert_node_insert_sets_last_seen_at():
    """허브 announce와 같은 구조 — 노드 첫 리포트도 last_seen_at=now() INSERT."""
    engine = FakeSessionFactory([_node_row()])
    repo = PostgresNodeRepository(engine)

    repo.announce(
        Node.provision(
            hub_id=uuid4(),
            mac_address="AA:BB:CC:DD:EE:01",
            node_type=NodeType.SENSOR_NODE,
            now=_NOW,
        )
    )

    sql, _params = engine.calls[0]
    columns, values = _insert_columns_and_values(sql, "nodes")
    assert "last_seen_at" in columns
    assert len(columns) == len(values)
    assert values[columns.index("last_seen_at")] == "now()"
