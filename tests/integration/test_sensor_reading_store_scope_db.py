"""B-a — 센서 리딩의 매장 귀속을 aircon 페어링이 아닌 허브 소속으로 판단.

제품 결정: 노드가 에어컨에서 언페어돼도(aircon_id null) 그 노드의 리딩은
매장 로그에 계속 보여야 한다. nodes.aircon_id는 nullable(페어링 전에도
리포트)이라 aircon 조인 경로면 리딩이 누락된다 — 허브 경로(h.store_id)로
귀속을 판단한다. 타 매장 허브의 노드 리딩은 섞이면 안 된다.

로컬 Postgres(compose)가 떠 있을 때만 실행 — 없으면 skip.
가드 계약(스킵/실패 조건)은 `tests/integration/conftest.py` 한 곳에 있다.
"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from sqlalchemy import text

from sqlalchemy.orm import sessionmaker

from app.core.adapters.outbound.persistence.repositories.postgres_device_command_repository import (
    PostgresDeviceCommandRepository,
)
from app.core.adapters.outbound.persistence.queries.postgres_insights_queries import (
    PostgresInsightsQueries,
)
from app.core.adapters.outbound.persistence.queries.postgres_store_queries import PostgresStoreQueries
from app.core.adapters.outbound.persistence.repositories.postgres_telemetry_repository import (
    PostgresTelemetryRepository,
)

from tests.integration.conftest import make_integration_engine, purge_devices, seed_devices


from tests.integration.conftest import DB_URL

STORE_ID = UUID("019700ff-0000-7000-8000-0000000000a7")
OTHER_STORE_ID = UUID("019700ff-0000-7000-8000-0000000000a8")
HUB_ID = UUID("019700ff-0000-7000-8000-0000000000b7")
OTHER_HUB_ID = UUID("019700ff-0000-7000-8000-0000000000b8")
SENSOR_NODE_ID = UUID("019700ff-0000-7000-8000-0000000000c7")
OTHER_SENSOR_NODE_ID = UUID("019700ff-0000-7000-8000-0000000000c8")


def _make_engine():
    return make_integration_engine(DB_URL)


@pytest.fixture()
def engine():
    engine = _make_engine()
    _cleanup(engine)
    _seed_base(engine)
    yield engine
    _cleanup(engine)
    engine.dispose()


def _seed_base(engine) -> None:
    with engine.begin() as conn:
        for store_id, name in (
            (STORE_ID, "Ba 본 매장"),
            (OTHER_STORE_ID, "Ba 타 매장"),
        ):
            conn.execute(
                text(
                    """
                    insert into stores (id, name, address, region, store_type, status)
                    values (:id, :name, '주소', '지역', 'CAFE', 'ACTIVE')
                    """
                ),
                {"id": str(store_id), "name": name},
            )
        for hub_id, store_id in ((HUB_ID, STORE_ID), (OTHER_HUB_ID, OTHER_STORE_ID)):
            # 물건이 먼저다 — 대장(`devices`)에 없는 MAC 은 배치 줄을 못 만든다(20260813_0001).
            seed_devices(conn, (f"BA:{str(hub_id)[-8:]}", "HUB"))
            conn.execute(
                text(
                    """
                    insert into hubs (id, store_id, name, mac_address, firmware_version, status, last_seen_at)
                    values (:id, :store_id, 'Ba 허브', :mac, '1.0.0', 'ONLINE', now())
                    """
                ),
                {"id": str(hub_id), "store_id": str(store_id), "mac": f"BA:{str(hub_id)[-8:]}"},
            )
        for node_id, hub_id in ((SENSOR_NODE_ID, HUB_ID), (OTHER_SENSOR_NODE_ID, OTHER_HUB_ID)):
            seed_devices(conn, (f"BA:{str(node_id)[-8:]}", "SENSOR_NODE"))
            conn.execute(
                text(
                    """
                    insert into nodes (id, aircon_id, hub_id, mac_address, node_type, firmware_version, status, last_seen_at)
                    values (:id, null, :hub_id, :mac, 'SENSOR_NODE', '1.0.0', 'ONLINE', now())
                    """
                ),
                {"id": str(node_id), "hub_id": str(hub_id), "mac": f"BA:{str(node_id)[-8:]}"},
            )


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        for node_id in (SENSOR_NODE_ID, OTHER_SENSOR_NODE_ID):
            conn.execute(text("delete from sensor_readings where node_id = :id"), {"id": str(node_id)})
            conn.execute(text("delete from nodes where id = :id"), {"id": str(node_id)})
        for hub_id in (HUB_ID, OTHER_HUB_ID):
            conn.execute(text("delete from hubs where id = :id"), {"id": str(hub_id)})
        # 배치 줄을 지운 뒤 대장 줄 — FK 방향이 그렇다.
        purge_devices(
            conn,
            *(
                f"BA:{str(device_id)[-8:]}"
                for device_id in (HUB_ID, OTHER_HUB_ID, SENSOR_NODE_ID, OTHER_SENSOR_NODE_ID)
            ),
        )
        for store_id in (STORE_ID, OTHER_STORE_ID):
            conn.execute(text("delete from aircons where store_id = :id"), {"id": str(store_id)})
            conn.execute(text("delete from stores where id = :id"), {"id": str(store_id)})


def _insert_reading(
    engine,
    node_id: UUID,
    temperature: float,
    minutes_ago: int = 1,
) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into sensor_readings (id, node_id, temperature, humidity, measured_at)
                values (:id, :node_id, :temperature, 50.0, now() - make_interval(mins => :minutes_ago))
                """
            ),
            {
                "id": str(uuid4()),
                "node_id": str(node_id),
                "temperature": temperature,
                "minutes_ago": minutes_ago,
            },
        )


def _pair_then_unpair(engine) -> None:
    """에어컨에 페어링했다가 언페어(aircon_id null) — 리딩은 유지돼야 한다."""
    aircon_id = uuid4()
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into aircons (id, store_id, name, brand, protocol, rated_kw, status)
                values (:id, :store_id, :name, 'WINIA', 'TCL112AC', 2.5, 'ACTIVE')
                """
            ),
            {"id": str(aircon_id), "store_id": str(STORE_ID), "name": f"Ba 에어컨 {uuid4().hex[:6]}"},
        )
        conn.execute(
            text("update nodes set aircon_id = :aircon_id where id = :id"),
            {"aircon_id": str(aircon_id), "id": str(SENSOR_NODE_ID)},
        )
        conn.execute(
            text("update nodes set aircon_id = null where id = :id"),
            {"id": str(SENSOR_NODE_ID)},
        )


def test_readings_survive_node_unpair(engine):
    """노드 언페어(aircon_id null) 후에도 매장 readings 조회에 리딩 잔존."""
    repo = PostgresTelemetryRepository(engine)
    _insert_reading(engine, SENSOR_NODE_ID, temperature=24.5)
    _pair_then_unpair(engine)

    logs = repo.find_sensor_readings(str(STORE_ID))

    assert logs is not None
    assert [log.node_id for log in logs] == [str(SENSOR_NODE_ID)]
    assert logs[0].temperature_c == 24.5


def test_readings_exclude_other_store_hub_nodes(engine):
    """타 매장 허브 소속 노드의 리딩은 혼입되지 않는다."""
    repo = PostgresTelemetryRepository(engine)
    _insert_reading(engine, SENSOR_NODE_ID, temperature=24.5)
    _insert_reading(engine, OTHER_SENSOR_NODE_ID, temperature=99.9)

    logs = repo.find_sensor_readings(str(STORE_ID))

    assert logs is not None
    assert {log.node_id for log in logs} == {str(SENSOR_NODE_ID)}


def test_mobile_home_snapshot_latest_sensor_survives_unpair(engine):
    """모바일 홈 스냅샷의 최신 리딩도 허브 귀속 기준 — 언페어 노드 리딩 유지."""
    queries = PostgresStoreQueries(sessionmaker(_make_engine()))
    _insert_reading(engine, SENSOR_NODE_ID, temperature=26.0)
    _pair_then_unpair(engine)

    snapshot = queries.get_store_status_snapshot(str(STORE_ID))

    assert snapshot is not None
    assert snapshot.latest_temperature_c == 26.0


def test_dashboard_reads_raise_when_store_does_not_exist(engine):
    """존재하지 않는 매장이면 저장소가 도메인 에러로 확정한다(반환값에 싣지 않는다).

    한때 '매장 없음'을 None으로 돌려주고 호출자가 디코딩했다. 그 신호를 소비처마다
    다르게(에러로 승격 / 빈 값으로 대체) 다뤄 같은 상황에서 응답이 갈렸다.
    이제 저장소가 확정하므로 세 조회 모두 같은 도메인 에러를 낸다.
    절감 입력 조회는 저장소가 갈렸어도(insights) 같은 에러를 내야 한다.
    """
    from app.common.error import AppException, StoreErrorCode

    repo = PostgresDeviceCommandRepository(sessionmaker(engine))
    telemetry_repository = PostgresTelemetryRepository(engine)
    insights_repo = PostgresInsightsQueries(sessionmaker(_make_engine()))
    missing_store = str(uuid4())

    for call in (
        lambda: telemetry_repository.find_sensor_readings(missing_store),
        lambda: repo.find_all(store_id=missing_store),
        lambda: insights_repo.get_dashboard_savings_estimate_inputs(missing_store, "today"),
    ):
        with pytest.raises(AppException) as exc_info:
            call()
        assert exc_info.value.error_code == StoreErrorCode.STORE_NOT_FOUND


def test_dashboard_reads_return_empty_for_existing_store_without_rows(engine):
    """매장은 있는데 데이터가 없으면 빈 목록이다 — '없음'과 '매장 없음'은 다른 상황이다."""
    repo = PostgresDeviceCommandRepository(sessionmaker(engine))

    assert repo.find_all(store_id=str(OTHER_STORE_ID)) == []
