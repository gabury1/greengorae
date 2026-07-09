"""BE7 — 허브/노드 오프라인 lazy 표시 단위 테스트.

펌웨어는 30초 주기로 리포트한다. DB status가 ONLINE이어도 last_seen_at이
임계(기본 90초 = 30s×3)보다 오래되면 조회 시 OFFLINE으로 '표시만' 한다
(DB status 불변 — 다음 리포트 도착 시 자연 복귀).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from app.core.adapters.outbound.postgres_device_repository import PostgresDeviceRepository


class FakeResult:
    def __init__(self, rows):
        self.rows = rows

    def mappings(self):
        return self

    def all(self):
        return self.rows

    def first(self):
        return self.rows[0] if self.rows else None


class FakeConnection:
    def __init__(self, rows):
        self.rows = rows

    def execute(self, statement, params: dict[str, Any] | None = None):
        return FakeResult(self.rows)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return None


class FakeEngine:
    def __init__(self, rows):
        self.rows = rows

    def connect(self):
        return FakeConnection(self.rows)

    def begin(self):
        return FakeConnection(self.rows)


def _hub_row(*, last_seen_at, status="ONLINE", created_at=None):
    now = datetime.now(timezone.utc)
    return {
        "id": uuid4(),
        "store_id": uuid4(),
        "name": "허브",
        "mac_address": "AA:BB:CC:DD:EE:00",
        "firmware_version": "1.0.0",
        "ip_address": None,
        "status": status,
        "node_count": 0,
        "last_seen_at": last_seen_at,
        "created_at": created_at or now,
        "updated_at": now,
    }


def _node_row(*, last_seen_at, status="ONLINE"):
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
        "status": status,
        "last_seen_at": last_seen_at,
        "created_at": now,
        "updated_at": now,
    }


def test_stale_online_hub_displays_offline():
    stale = datetime.now(timezone.utc) - timedelta(seconds=120)
    repo = PostgresDeviceRepository(FakeEngine([_hub_row(last_seen_at=stale)]), offline_threshold_seconds=90)

    hubs = repo.find_hubs_by_store(uuid4())

    assert hubs[0].status == "OFFLINE"


def test_fresh_online_hub_stays_online():
    fresh = datetime.now(timezone.utc) - timedelta(seconds=10)
    repo = PostgresDeviceRepository(FakeEngine([_hub_row(last_seen_at=fresh)]), offline_threshold_seconds=90)

    hubs = repo.find_hubs_by_store(uuid4())

    assert hubs[0].status == "ONLINE"


def test_stale_online_node_displays_offline():
    stale = datetime.now(timezone.utc) - timedelta(seconds=120)
    repo = PostgresDeviceRepository(FakeEngine([_node_row(last_seen_at=stale)]), offline_threshold_seconds=90)

    nodes = repo.find_unassigned_nodes(uuid4())

    assert nodes[0].status == "OFFLINE"


def test_provisioning_device_is_not_marked_offline():
    """PROVISIONING은 아직 연결 전 상태 — 임계와 무관하게 그대로 둔다."""
    stale = datetime.now(timezone.utc) - timedelta(seconds=600)
    repo = PostgresDeviceRepository(
        FakeEngine([_hub_row(last_seen_at=stale, status="PROVISIONING")]),
        offline_threshold_seconds=90,
    )

    hubs = repo.find_hubs_by_store(uuid4())

    assert hubs[0].status == "PROVISIONING"


def test_node_maps_setpoint_offset_from_row():
    """TG-159: nodes.setpoint_offset 컬럼이 Node 도메인 모델로 매핑된다."""
    fresh = datetime.now(timezone.utc) - timedelta(seconds=10)
    row = _node_row(last_seen_at=fresh)
    row["setpoint_offset"] = -1.5
    repo = PostgresDeviceRepository(FakeEngine([row]), offline_threshold_seconds=90)

    nodes = repo.find_unassigned_nodes(uuid4())

    assert nodes[0].setpoint_offset == -1.5


def test_node_defaults_setpoint_offset_when_column_absent():
    """롤링배포(코드-선-마이그) 안전: 컬럼 없는 row도 0.0으로 매핑(하드에러 금지)."""
    fresh = datetime.now(timezone.utc) - timedelta(seconds=10)
    row = _node_row(last_seen_at=fresh)  # setpoint_offset 키 없음
    repo = PostgresDeviceRepository(FakeEngine([row]), offline_threshold_seconds=90)

    nodes = repo.find_unassigned_nodes(uuid4())

    assert nodes[0].setpoint_offset == 0.0


def test_online_hub_without_last_seen_falls_back_to_created_at():
    """last_seen_at이 null인 갓 등록 허브는 created_at 기준으로 판정한다."""
    old_created = datetime.now(timezone.utc) - timedelta(minutes=30)
    repo = PostgresDeviceRepository(
        FakeEngine([_hub_row(last_seen_at=None, created_at=old_created)]),
        offline_threshold_seconds=90,
    )

    hubs = repo.find_hubs_by_store(uuid4())

    assert hubs[0].status == "OFFLINE"
