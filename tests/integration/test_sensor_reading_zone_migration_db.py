"""`20261002_0001` 이 `sensor_readings` 에 연 존 귀속 칸 — 실 DB 통합 테스트.

`sensor_readings.zone_id` 는 리딩이 **저장되는 순간** 그 노드가 속한 존이다. 노드를 다른
존·매장으로 옮겨도 옛 기록이 옛 존에 남게 하려는 칸이라, 조회 순간의 매핑을 따라가지 않는다.
여기서 재는 것은 셋이다.

- **되채움이 오늘의 매핑을 그대로 옮긴다.** 에어컨에 페어링돼 있고 그 에어컨이 존에 배정된
  노드의 기록만 채워진다. 언페어 노드·존 없는 에어컨의 노드는 `NULL` 로 남는다 — 모르는
  존을 지어내지 않는다. 되채움은 `created_at` 을 안 건드린다(칸이 생긴 것이지 리딩이 바뀐 것이
  아니다).
- **왕복이 칸·FK·인덱스를 그대로 되살린다.**
- **FK 가 실제로 걸려 있다.** 없는 존을 가리키는 리딩은 저장되지 않는다.

마이그레이션은 트랜잭션 하나 안에서 재생하고 끝에 롤백한다
(`test_zone_schedule_manual_kind_db` 와 같은 근거) — 공유 DB 의 스키마를 전역으로 바꾸면
형제 통합 테스트가 거짓 실패한다. 로컬 Postgres 가 떠 있을 때만 실행 — 가드 계약은
`tests/integration/conftest.py` 한 곳에 있다.
"""

from __future__ import annotations

import importlib.util
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from uuid6 import uuid7

from tests.integration.conftest import DB_URL, make_integration_engine, seed_devices


# 이 파일 전용 id 블록. 전부 롤백되는 트랜잭션 안에서만 산다.
STORE_ID = UUID("019701ce-0000-7000-8000-000002980a01")
ZONE_ID = UUID("019701ce-0000-7000-8000-000002980b01")
AIRCON_IN_ZONE = UUID("019701ce-0000-7000-8000-000002980c01")
AIRCON_WITHOUT_ZONE = UUID("019701ce-0000-7000-8000-000002980c02")
HUB_ID = UUID("019701ce-0000-7000-8000-000002980d01")
NODE_PAIRED = UUID("019701ce-0000-7000-8000-000002980e01")
NODE_PAIRED_WITHOUT_ZONE = UUID("019701ce-0000-7000-8000-000002980e02")
NODE_UNPAIRED = UUID("019701ce-0000-7000-8000-000002980e03")
HUB_MAC = "29:80:00:00:0D:01"

# 되채움이 이 값을 안 움직이는지 보려면 DB 시계와 확실히 다른 값이어야 한다.
_CREATED = datetime(2026, 9, 1, 3, 4, 5, tzinfo=timezone.utc)


@pytest.fixture()
def engine():
    engine = make_integration_engine(
        DB_URL,
        required_tables={"sensor_readings": "20260606_0001_mvp_schema", "zones": "20260814_0001_add_zones"},
    )
    yield engine
    engine.dispose()


def _migration_module():
    """`20261002_0001` 모듈을 경로로 불러온다 — 숫자로 시작해 `import` 문으로는 못 부른다.

    칸·제약 이름을 여기 베껴 적지 않는다 — 베끼면 마이그레이션이 이름을 바꿔도 이 테스트가
    옛 이름을 쥔 채 계속 초록이다.
    """
    path = Path(__file__).resolve().parents[2] / "migrations" / "versions"
    path = path / "20261002_0001_sensor_reading_zone.py"
    spec = importlib.util.spec_from_file_location("migration_20261002_0001", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(conn, step) -> None:
    """마이그레이션의 한 방향을 받은 연결 위에서 돌린다 — 커밋은 부르는 쪽이 정한다."""
    with Operations.context(MigrationContext.configure(conn)):
        step()


def _seed_world(conn) -> None:
    """매장 하나 · 존 하나 · 에어컨 둘(존 배정 · 미배정) · 허브 하나 · 노드 셋."""
    conn.execute(
        text(
            """
            insert into stores (id, name, address, region, store_type, status)
            values (:id, '귀속 IT 매장', '주소', '지역', 'CAFE', 'ACTIVE')
            """
        ),
        {"id": str(STORE_ID)},
    )
    conn.execute(
        text("insert into zones (id, store_id, name) values (:id, :store_id, '라운지')"),
        {"id": str(ZONE_ID), "store_id": str(STORE_ID)},
    )
    for aircon_id, zone_id, name in (
        (AIRCON_IN_ZONE, ZONE_ID, "I1 라운지"),
        (AIRCON_WITHOUT_ZONE, None, "I2 미배정"),
    ):
        conn.execute(
            text(
                """
                insert into aircons (id, store_id, zone_id, name, brand, protocol, rated_kw, status)
                values (:id, :store_id, :zone_id, :name, 'WINIA', 'TCL112AC', 2.5, 'ACTIVE')
                """
            ),
            {
                "id": str(aircon_id),
                "store_id": str(STORE_ID),
                "zone_id": str(zone_id) if zone_id else None,
                "name": name,
            },
        )
    seed_devices(conn, (HUB_MAC, "HUB"))
    conn.execute(
        text(
            """
            insert into hubs (id, store_id, name, mac_address, firmware_version, status)
            values (:id, :store_id, '귀속 IT 허브', :mac, '1.0.0', 'ONLINE')
            """
        ),
        {"id": str(HUB_ID), "store_id": str(STORE_ID), "mac": HUB_MAC},
    )
    for node_id, aircon_id in (
        (NODE_PAIRED, AIRCON_IN_ZONE),
        (NODE_PAIRED_WITHOUT_ZONE, AIRCON_WITHOUT_ZONE),
        (NODE_UNPAIRED, None),
    ):
        mac = f"29:80:00:00:0E:{str(node_id)[-2:]}"
        seed_devices(conn, (mac, "SENSOR_NODE"))
        conn.execute(
            text(
                """
                insert into nodes (id, aircon_id, hub_id, mac_address, node_type, firmware_version, status)
                values (:id, :aircon_id, :hub_id, :mac, 'SENSOR_NODE', '1.0.0', 'ONLINE')
                """
            ),
            {
                "id": str(node_id),
                "aircon_id": str(aircon_id) if aircon_id else None,
                "hub_id": str(HUB_ID),
                "mac": mac,
            },
        )


def _insert_legacy_reading(conn, node_id: UUID) -> UUID:
    """귀속 칸이 없던 시절 모양 그대로 한 줄을 넣는다."""
    reading_id = uuid7()
    conn.execute(
        text(
            """
            insert into sensor_readings (id, node_id, temperature, measured_at, created_at)
            values (:id, :node_id, 24.5, now(), :created_at)
            """
        ),
        {"id": str(reading_id), "node_id": str(node_id), "created_at": _CREATED},
    )
    return reading_id


def _columns(conn, module) -> dict[str, str]:
    return {
        row.column_name: row.is_nullable
        for row in conn.execute(
            text(
                """
                select column_name, is_nullable from information_schema.columns
                where table_schema = 'public' and table_name = :table
                """
            ),
            {"table": module._TABLE},
        )
    }


def test_backfill_follows_todays_pairing_and_leaves_the_unknown_null(engine) -> None:
    """페어링+존 → 그 존 / 존 없는 에어컨 · 언페어 → NULL. `created_at` 은 그대로다."""
    module = _migration_module()
    with engine.connect() as conn:
        transaction = conn.begin()
        try:
            _seed_world(conn)
            _run(conn, module.downgrade)
            readings = {
                node_id: _insert_legacy_reading(conn, node_id)
                for node_id in (
                    NODE_PAIRED,
                    NODE_PAIRED_WITHOUT_ZONE,
                    NODE_UNPAIRED,
                )
            }

            _run(conn, module.upgrade)

            stored = {
                row.id: row
                for row in conn.execute(
                    text(
                        f"select id, {module._COLUMN} as zone_id, created_at from sensor_readings where id = any(:ids)"
                    ),
                    {"ids": [str(reading_id) for reading_id in readings.values()]},
                )
            }
            assert stored[readings[NODE_PAIRED]].zone_id == ZONE_ID
            assert stored[readings[NODE_PAIRED_WITHOUT_ZONE]].zone_id is None
            assert stored[readings[NODE_UNPAIRED]].zone_id is None
            assert {row.created_at for row in stored.values()} == {_CREATED}
        finally:
            transaction.rollback()


def test_down_then_up_restores_the_column_the_foreign_key_and_the_index(engine) -> None:
    module = _migration_module()
    with engine.connect() as conn:
        transaction = conn.begin()
        try:
            _run(conn, module.downgrade)
            assert module._COLUMN not in _columns(conn, module)

            _run(conn, module.upgrade)
            assert _columns(conn, module)[module._COLUMN] == "YES"

            fk = conn.execute(
                text(
                    """
                    select confdeltype, confrelid::regclass::text as target
                    from pg_constraint
                    where conname = :name and conrelid = 'sensor_readings'::regclass
                    """
                ),
                {"name": module._FOREIGN_KEY},
            ).one()
            assert fk.target == "zones"
            assert fk.confdeltype == "a"  # NO ACTION — 존 삭제 슬롯이 먼저 귀속을 푼다

            index = conn.execute(
                text("select indexdef from pg_indexes where indexname = :name"),
                {"name": module._INDEX},
            ).scalar_one()
            assert f"({module._COLUMN}, measured_at DESC)" in index
        finally:
            transaction.rollback()


def test_a_reading_cannot_point_at_a_missing_zone(engine) -> None:
    with engine.connect() as conn:
        transaction = conn.begin()
        try:
            _seed_world(conn)
            with pytest.raises(IntegrityError):
                conn.execute(
                    text(
                        """
                        insert into sensor_readings (id, node_id, zone_id, temperature, measured_at)
                        values (:id, :node_id, :zone_id, 24.5, now())
                        """
                    ),
                    {"id": str(uuid7()), "node_id": str(NODE_PAIRED), "zone_id": str(uuid7())},
                )
        finally:
            transaction.rollback()
