"""센서 리딩의 매장 귀속 — 대시보드 센서 로그는 리딩이 저장 순간 적은 존의 매장으로 거른다.

노드를 옮겨도 데이터는 옮겨지지 않는다. 리딩은 저장 순간 노드가 속한 존(`zone_id`)을
들고 있고, 매장은 그 존의 `store_id` 로 따라온다 — 지금 노드가 어느 허브·에어컨에 붙어
있는지로 다시 풀지 않는다. 그래서

- 페어링 중에 저장된 리딩은 노드가 언페어(`aircon_id` null)된 뒤에도 매장 로그에 남는다.
- 노드를 다른 매장으로 옮겨도 옛 리딩은 옛 매장 로그에 남고 새 매장 로그에는 안 나온다.
- 존 없이 저장된 리딩(에어컨에 안 물린 노드의 것)은 매장을 알 길이 없어 매장 로그에
  안 나온다. 노드 기준으로는 그대로 남는다.
- 타 매장 존의 리딩은 섞이면 안 된다.

모바일 홈 스냅샷의 최신 리딩은 최근값 조회라 지금도 허브 소속으로 매장을 판단한다.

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
ZONE_ID = UUID("019700ff-0000-7000-8000-0000000000d7")
OTHER_ZONE_ID = UUID("019700ff-0000-7000-8000-0000000000d8")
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
        for zone_id, store_id in ((ZONE_ID, STORE_ID), (OTHER_ZONE_ID, OTHER_STORE_ID)):
            conn.execute(
                text("insert into zones (id, store_id, name) values (:id, :store_id, 'Ba 홀')"),
                {"id": str(zone_id), "store_id": str(store_id)},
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
            # 존은 에어컨이 참조하므로 그 뒤다(`aircons.zone_id` FK).
            conn.execute(text("delete from zones where store_id = :id"), {"id": str(store_id)})
            conn.execute(text("delete from stores where id = :id"), {"id": str(store_id)})


def _insert_reading(
    engine,
    node_id: UUID,
    zone_id: UUID | None,
    temperature: float,
    minutes_ago: int = 1,
) -> None:
    """`zone_id` 는 저장 순간 그 노드가 속했던 존이다 — 저장 경로가 적는 값을 손으로 적는다."""
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into sensor_readings (id, node_id, zone_id, temperature, humidity, measured_at)
                values (:id, :node_id, :zone_id, :temperature, 50.0,
                        now() - make_interval(mins => :minutes_ago))
                """
            ),
            {
                "id": str(uuid4()),
                "node_id": str(node_id),
                "zone_id": str(zone_id) if zone_id else None,
                "temperature": temperature,
                "minutes_ago": minutes_ago,
            },
        )


def _pair(engine, node_id: UUID, *, store_id: UUID, zone_id: UUID) -> None:
    """그 매장·존의 에어컨을 하나 세워 노드를 붙인다."""
    aircon_id = uuid4()
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into aircons (id, store_id, zone_id, name, brand, protocol, rated_kw, status)
                values (:id, :store_id, :zone_id, :name, 'WINIA', 'TCL112AC', 2.5, 'ACTIVE')
                """
            ),
            {
                "id": str(aircon_id),
                "store_id": str(store_id),
                "zone_id": str(zone_id),
                "name": f"Ba 에어컨 {uuid4().hex[:6]}",
            },
        )
        conn.execute(
            text("update nodes set aircon_id = :aircon_id where id = :id"),
            {"aircon_id": str(aircon_id), "id": str(node_id)},
        )


def _unpair(engine, node_id: UUID) -> None:
    with engine.begin() as conn:
        conn.execute(text("update nodes set aircon_id = null where id = :id"), {"id": str(node_id)})


def _move_to_hub(engine, node_id: UUID, hub_id: UUID) -> None:
    """노드를 다른 허브로 옮긴다 — 이미 저장된 리딩은 손대지 않는다."""
    with engine.begin() as conn:
        conn.execute(
            text("update nodes set aircon_id = null, hub_id = :hub_id where id = :id"),
            {"hub_id": str(hub_id), "id": str(node_id)},
        )


def test_readings_survive_node_unpair(engine):
    """페어링 중에 저장된 리딩은 노드를 언페어(aircon_id null)한 뒤에도 매장 로그에 남는다."""
    repo = PostgresTelemetryRepository(engine)
    _pair(engine, SENSOR_NODE_ID, store_id=STORE_ID, zone_id=ZONE_ID)
    _insert_reading(engine, SENSOR_NODE_ID, ZONE_ID, temperature=24.5)
    _unpair(engine, SENSOR_NODE_ID)

    logs = repo.find_sensor_readings(str(STORE_ID))

    assert logs is not None
    assert [log.node_id for log in logs] == [str(SENSOR_NODE_ID)]
    assert logs[0].temperature_c == 24.5


def test_moved_node_readings_stay_in_the_old_store(engine):
    """노드를 다른 매장으로 옮겨도 옛 리딩은 옛 매장 로그에 남고, 새 매장 로그에는 안 나온다.

    옮긴 뒤의 리딩은 새 매장 로그에만 나온다 — 노드가 지금 붙은 허브로 매장을 다시 풀지 않는다.
    """
    repo = PostgresTelemetryRepository(engine)
    _pair(engine, SENSOR_NODE_ID, store_id=STORE_ID, zone_id=ZONE_ID)
    _insert_reading(engine, SENSOR_NODE_ID, ZONE_ID, temperature=24.5, minutes_ago=2)
    _move_to_hub(engine, SENSOR_NODE_ID, OTHER_HUB_ID)
    _pair(engine, SENSOR_NODE_ID, store_id=OTHER_STORE_ID, zone_id=OTHER_ZONE_ID)
    _insert_reading(engine, SENSOR_NODE_ID, OTHER_ZONE_ID, temperature=31.0, minutes_ago=1)

    old_store = repo.find_sensor_readings(str(STORE_ID))
    new_store = repo.find_sensor_readings(str(OTHER_STORE_ID))

    assert [log.temperature_c for log in old_store] == [24.5]
    assert [log.temperature_c for log in new_store] == [31.0]


def test_readings_without_zone_are_not_in_the_store_log(engine):
    """존 없이 저장된 리딩(에어컨에 안 물린 노드의 것)은 매장 로그에 안 나온다.

    리딩이 들고 있는 것은 노드와 존뿐이라, 존이 없으면 저장 순간의 매장을 알 길이 없다.
    노드가 지금 붙은 허브로 매장을 풀면 노드를 옮길 때 그 리딩도 따라가므로 그 길로 가지
    않는다. 같은 매장 허브 노드의 것이어도 마찬가지다.
    """
    repo = PostgresTelemetryRepository(engine)
    _insert_reading(engine, SENSOR_NODE_ID, None, temperature=24.5, minutes_ago=2)
    _pair(engine, SENSOR_NODE_ID, store_id=STORE_ID, zone_id=ZONE_ID)
    _insert_reading(engine, SENSOR_NODE_ID, ZONE_ID, temperature=26.0, minutes_ago=1)

    logs = repo.find_sensor_readings(str(STORE_ID))

    assert [log.temperature_c for log in logs] == [26.0]


def test_readings_exclude_other_store_zones(engine):
    """타 매장 존의 리딩은 혼입되지 않는다."""
    repo = PostgresTelemetryRepository(engine)
    _insert_reading(engine, SENSOR_NODE_ID, ZONE_ID, temperature=24.5)
    _insert_reading(engine, OTHER_SENSOR_NODE_ID, OTHER_ZONE_ID, temperature=99.9)

    logs = repo.find_sensor_readings(str(STORE_ID))

    assert logs is not None
    assert {log.node_id for log in logs} == {str(SENSOR_NODE_ID)}


def test_mobile_home_snapshot_latest_sensor_survives_unpair(engine):
    """모바일 홈 스냅샷의 최신 리딩은 허브 귀속 기준 — 페어링 전 리딩도 언페어 뒤에 유지."""
    queries = PostgresStoreQueries(sessionmaker(_make_engine()))
    _insert_reading(engine, SENSOR_NODE_ID, None, temperature=26.0)
    _pair(engine, SENSOR_NODE_ID, store_id=STORE_ID, zone_id=ZONE_ID)
    _unpair(engine, SENSOR_NODE_ID)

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
