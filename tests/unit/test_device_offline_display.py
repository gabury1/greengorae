"""BE7 — 허브/노드 오프라인 lazy 표시 단위 테스트.

DB status가 ONLINE이어도 last_seen_at이 임계보다 오래되면 조회 시
OFFLINE으로 '표시만' 한다 (DB status 불변 — 다음 리포트 도착 시 자연 복귀).

임계는 장비 종류별로 다르다:
  - 노드: 센서 리포트 주기 30s×3 = 기본 90초
  - 허브: heartbeat(hub_status) 주기 5분×3 = 기본 900초
    (QoS0 heartbeat 1회 유실에 OFFLINE 깜빡임 방지 — 최소 2주기+여유)

정본 저장소가 엔티티별로 갈리면서 허브 케이스는 PostgresHubRepository, 노드 케이스는
PostgresNodeRepository 를 쓴다. 허브 케이스에서 `offline_threshold_seconds=90`(노드 임계)
인자가 사라진 것은 기대값 변경이 아니다 — 원래도 죽은 인자였다(허브 판정은 항상 허브
임계를 탔다). 이제는 타입이 그 사실을 강제한다: 허브 저장소는 노드 임계를 아예 못 받는다.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from sqlalchemy.exc import MultipleResultsFound

from app.core.adapters.outbound.persistence.repositories.postgres_hub_repository import PostgresHubRepository
from app.core.adapters.outbound.persistence.repositories.postgres_node_repository import (
    PostgresNodeRepository,
)
from app.core.ports.repositories.store_scope import ANY_STORE


class FakeResult:
    def __init__(self, rows):
        self.rows = rows

    def mappings(self):
        return self

    def all(self):
        return self.rows

    def first(self):
        return self.rows[0] if self.rows else None

    def one_or_none(self):
        # 단건 슬롯(find·find_by)이 쓰는 갈래 — 2행이면 실 드라이버처럼 터뜨린다.
        # 조용히 첫 행을 돌려주면 `| None` 이 거짓말이 된 것을 fake 가 감춘다.
        if len(self.rows) > 1:
            raise MultipleResultsFound("fake: 단건 슬롯인데 2행이 나왔다")
        return self.rows[0] if self.rows else None


class FakeSession:
    def __init__(self, rows):
        self.rows = rows

    def execute(self, statement, params: dict[str, Any] | None = None):
        return FakeResult(self.rows)

    def commit(self):
        return None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return None


class FakeSessionFactory:
    """`sessionmaker()` 대역 — 호출될 때마다 지정된 rows를 반환하는 FakeSession."""

    def __init__(self, rows):
        self.rows = rows

    def __call__(self):
        return FakeSession(self.rows)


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
    """허브 임계(기본 900초)를 넘긴 허브는 OFFLINE으로 표시된다."""
    stale = datetime.now(timezone.utc) - timedelta(seconds=1000)
    repo = PostgresHubRepository(FakeSessionFactory([_hub_row(last_seen_at=stale)]))

    hubs = repo.find_all(store_id=uuid4())

    assert hubs[0].status == "OFFLINE"


def test_fresh_online_hub_stays_online():
    fresh = datetime.now(timezone.utc) - timedelta(seconds=10)
    repo = PostgresHubRepository(FakeSessionFactory([_hub_row(last_seen_at=fresh)]))

    hubs = repo.find_all(store_id=uuid4())

    assert hubs[0].status == "ONLINE"


def test_hub_within_heartbeat_threshold_stays_online():
    """heartbeat 1회 유실(마지막 수신 10분 전)로는 허브가 OFFLINE으로 깜빡이지 않는다.

    허브 liveness는 5분 주기 hub_status heartbeat 기준 — 노드 임계(90초)를
    허브에 그대로 쓰면 heartbeat 사이 구간이 전부 OFFLINE으로 보인다.
    """
    stale_for_node_but_fresh_for_hub = datetime.now(timezone.utc) - timedelta(seconds=600)
    repo = PostgresHubRepository(
        FakeSessionFactory([_hub_row(last_seen_at=stale_for_node_but_fresh_for_hub)])
    )

    hubs = repo.find_all(store_id=uuid4())

    assert hubs[0].status == "ONLINE"


def test_hub_threshold_is_overridable():
    """허브 임계는 설정 주입값을 따른다 (하드코딩 금지)."""
    stale = datetime.now(timezone.utc) - timedelta(seconds=600)
    repo = PostgresHubRepository(
        FakeSessionFactory([_hub_row(last_seen_at=stale)]),
        hub_offline_threshold_seconds=300,
    )

    hubs = repo.find_all(store_id=uuid4())

    assert hubs[0].status == "OFFLINE"


def test_stale_online_node_displays_offline():
    """노드는 여전히 센서 리포트 주기 기준 임계(90초)로 판정된다.

    허브 임계(900초)가 노드까지 끌어올리면 센서 죽음 감지가 15분 늦어진다.
    """
    stale = datetime.now(timezone.utc) - timedelta(seconds=120)
    repo = PostgresNodeRepository(
        FakeSessionFactory([_node_row(last_seen_at=stale)]), offline_threshold_seconds=90
    )

    nodes = repo.find_all(store_id=uuid4())

    assert nodes[0].status == "OFFLINE"


def test_settings_hub_threshold_default_covers_two_heartbeats():
    """설정 기본값 검증 — 허브 임계 ≥ heartbeat 2주기+여유(900초), 노드 임계는 90초 유지."""
    from app.common.config import Settings

    settings = Settings(_env_file=None)

    assert settings.hub_offline_threshold_seconds >= 900
    assert settings.device_offline_threshold_seconds == 90


def test_provisioning_device_is_not_marked_offline():
    """PROVISIONING은 아직 연결 전 상태 — 임계와 무관하게 그대로 둔다."""
    stale = datetime.now(timezone.utc) - timedelta(seconds=600)
    repo = PostgresHubRepository(FakeSessionFactory([_hub_row(last_seen_at=stale, status="PROVISIONING")]))

    hubs = repo.find_all(store_id=uuid4())

    assert hubs[0].status == "PROVISIONING"


def test_node_maps_setpoint_offset_from_row():
    """TG-159: nodes.setpoint_offset 컬럼이 Node 도메인 모델로 매핑된다."""
    fresh = datetime.now(timezone.utc) - timedelta(seconds=10)
    row = _node_row(last_seen_at=fresh)
    row["setpoint_offset"] = -1.5
    repo = PostgresNodeRepository(FakeSessionFactory([row]), offline_threshold_seconds=90)

    nodes = repo.find_all(store_id=uuid4())

    assert nodes[0].setpoint_offset == -1.5


def test_node_defaults_setpoint_offset_when_column_absent():
    """롤링배포(코드-선-마이그) 안전: 컬럼 없는 row도 0.0으로 매핑(하드에러 금지)."""
    fresh = datetime.now(timezone.utc) - timedelta(seconds=10)
    row = _node_row(last_seen_at=fresh)  # setpoint_offset 키 없음
    repo = PostgresNodeRepository(FakeSessionFactory([row]), offline_threshold_seconds=90)

    nodes = repo.find_all(store_id=uuid4())

    assert nodes[0].setpoint_offset == 0.0


def test_online_hub_without_last_seen_falls_back_to_created_at():
    """last_seen_at이 null인 갓 등록 허브는 created_at 기준으로 판정한다."""
    old_created = datetime.now(timezone.utc) - timedelta(minutes=30)
    repo = PostgresHubRepository(FakeSessionFactory([_hub_row(last_seen_at=None, created_at=old_created)]))

    hubs = repo.find_all(store_id=uuid4())

    assert hubs[0].status == "OFFLINE"


# ---------------------------------------------------------------------------
# P1-c — 복원 갈래는 표시 판정을 담지 않는다
# ---------------------------------------------------------------------------
#
# 위 케이스들은 **화면으로 나가는** 읽기(목록·미등록·미배정)라 표시 판정을 담는다.
# 아래는 그 반대편이다: 엔티티를 쓰기로 되돌리는 읽기는 저장값 그대로여야 한다.
# U 슬롯은 통짜 UPDATE 라 복원이 한 필드라도 강하하면 그 값이 DB 에 굳는다 —
# 굳은 `OFFLINE` 은 `uq_nodes_active_aircon_type`(술어 `status in
# ('ONLINE','PROVISIONING')`)에서 빠져 같은 슬롯에 노드 둘이 앉는다.
# 두 갈래가 **같은 행·같은 경과 시간**에서 갈리는 것이 이 테스트의 전부다.


def test_find_restores_stored_status_verbatim():
    """`find` 는 표시 판정을 안 태운다 — 임계를 넘겨도 저장값 그대로."""
    stale = datetime.now(timezone.utc) - timedelta(seconds=1000)
    repo = PostgresHubRepository(FakeSessionFactory([_hub_row(last_seen_at=stale)]))

    hub = repo.find(store_id=uuid4(), hub_id=uuid4())

    assert hub.status == "ONLINE"


def test_find_with_any_store_restores_stored_status_verbatim():
    """경계 없는 arm(구 `find_hub_by_id`)도 같은 복원 갈래다."""
    stale = datetime.now(timezone.utc) - timedelta(seconds=1000)
    repo = PostgresHubRepository(FakeSessionFactory([_hub_row(last_seen_at=stale)]))

    hub = repo.find(store_id=ANY_STORE, hub_id=uuid4())

    assert hub.status == "ONLINE"


def test_find_by_mac_keeps_the_display_verdict():
    """`find_by` 는 표시 갈래다 — 등록 전에 화면에 보이던 상태를 그대로 읽는다."""
    stale = datetime.now(timezone.utc) - timedelta(seconds=1000)
    repo = PostgresHubRepository(FakeSessionFactory([_hub_row(last_seen_at=stale)]))

    hub = repo.find_by(mac_address="AA:BB:CC:DD:EE:00")

    assert hub.status == "OFFLINE"


def test_find_all_unregistered_arm_displays_offline():
    """미등록 풀(`store_id=None`)도 목록이라 표시 판정을 탄다."""
    stale = datetime.now(timezone.utc) - timedelta(seconds=1000)
    repo = PostgresHubRepository(FakeSessionFactory([_hub_row(last_seen_at=stale)]))

    hubs = repo.find_all(store_id=None)

    assert hubs[0].status == "OFFLINE"


def test_find_all_any_store_arm_displays_offline():
    """전역 arm 도 같은 표시 갈래다 — `None`(IS NULL)과 뜻이 다르다는 것을 여기서 잰다."""
    stale = datetime.now(timezone.utc) - timedelta(seconds=1000)
    repo = PostgresHubRepository(FakeSessionFactory([_hub_row(last_seen_at=stale)]))

    hubs = repo.find_all(store_id=ANY_STORE)

    assert hubs[0].status == "OFFLINE"


def test_find_node_restores_stored_status_verbatim():
    """`find`(구 `find_node`)는 페어링 판정·작업서 검증이 쓰는 복원 경로다 — 저장값 그대로."""
    stale = datetime.now(timezone.utc) - timedelta(seconds=120)
    repo = PostgresNodeRepository(
        FakeSessionFactory([_node_row(last_seen_at=stale)]), offline_threshold_seconds=90
    )

    node = repo.find(uuid4())

    assert node.status == "ONLINE"


def test_node_find_by_mac_restores_stored_status_verbatim():
    """노드 `find_by` 도 복원 갈래다.

    구 `find_node_by_aircon_and_type` 이 재던 자리다. 그 메서드는 부분 유니크
    `(aircon_id, node_type)` 이라 `find_by` 후보가 아니었고, 원자 `claim_slot` 안으로
    통째로 들어갔다(거기서는 엔티티를 안 세운다 — 슬롯을 비우는 UPDATE 한 문장이다).
    노드의 유일한 전면 유니크 자연키는 `uq_nodes_mac_address` 이고, 허브 `find_by` 와
    달리 표시 소비자가 없어 **저장값 그대로** 복원한다.
    """
    stale = datetime.now(timezone.utc) - timedelta(seconds=120)
    repo = PostgresNodeRepository(
        FakeSessionFactory([_node_row(last_seen_at=stale)]), offline_threshold_seconds=90
    )

    node = repo.find_by(mac_address="AA:BB:CC:DD:EE:01")

    assert node.status == "ONLINE"


def test_display_and_restore_split_on_the_same_row():
    """같은 행·같은 임계에서 두 갈래가 갈린다 — 표시는 OFFLINE, 복원은 ONLINE."""
    stale = datetime.now(timezone.utc) - timedelta(seconds=120)
    row = _node_row(last_seen_at=stale)
    repo = PostgresNodeRepository(FakeSessionFactory([row]), offline_threshold_seconds=90)

    displayed = repo.find_all(store_id=uuid4())[0]
    restored = repo.find(uuid4())

    assert displayed.status == "OFFLINE"
    assert restored.status == "ONLINE"
