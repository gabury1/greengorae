"""TG-193 — 모바일 Home 에어컨별 온도 배열.

제품 결정(v1):
- 에어컨 귀속은 nodes.aircon_id 페어링 기준(SENSOR_NODE) — 언페어 노드(aircon_id null)의
  리딩은 aircons에서 제외된다. 단, 매장 대표 sensor_status는 허브 경로(B-a) 귀속이라
  언페어 노드 리딩이 계속 잡힐 수 있다 — 의도된 차이.
- 에어컨 comfort는 매장 대표 정책(target range)으로 계산, automation_status는 매장 대표 값 공유.

로컬 Postgres(compose)가 떠 있을 때만 실행 — 없으면 skip.
가드 계약(스킵/실패 조건)은 `tests/integration/conftest.py` 한 곳에 있다.
"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.common.dependencies import get_current_session, get_mobile_home_usecase
from app.core.adapters.inbound.api_v1_router import api_v1_router
from app.core.adapters.outbound.persistence.queries.postgres_insights_queries import (
    PostgresInsightsQueries,
)
from app.core.adapters.outbound.persistence.queries.postgres_store_queries import PostgresStoreQueries
from app.core.application.auth import MobileSession
from app.core.application.store import GetMobileHomeUsecase
from app.core.domain.services.savings_estimate_service import SavingsEstimateService

from tests.integration.conftest import make_integration_engine, seed_devices


from tests.integration.conftest import DB_URL

STORE_ID = UUID("019701aa-0000-7000-8000-0000000000a1")
HUB_ID = UUID("019701aa-0000-7000-8000-0000000000b1")
AIRCON_1_ID = UUID("019701aa-0000-7000-8000-0000000000d1")  # 리딩 있음
AIRCON_2_ID = UUID("019701aa-0000-7000-8000-0000000000d2")  # 리딩 없음
NODE_1_ID = UUID("019701aa-0000-7000-8000-0000000000c1")  # 에어컨1 페어링
NODE_2_ID = UUID("019701aa-0000-7000-8000-0000000000c2")  # 에어컨2 페어링
UNPAIRED_NODE_ID = UUID("019701aa-0000-7000-8000-0000000000c3")  # 언페어(aircon_id null)
POLICY_ID = UUID("019701aa-0000-7000-8000-0000000000e1")
ZONE_ID = UUID("019701aa-0000-7000-8000-0000000000f1")  # 에어컨1만 여기 걸린다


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
        conn.execute(
            text(
                """
                insert into stores (id, name, address, region, store_type, status)
                values (:id, 'TG193 매장', '주소', '지역', 'CAFE', 'ACTIVE')
                """
            ),
            {"id": str(STORE_ID)},
        )
        conn.execute(
            text(
                """
                insert into control_policies (
                    id, store_id, name, mode, status,
                    min_target_temp, max_target_temp, default_target_temp,
                    temperature_deadband_c, min_command_interval_seconds
                )
                values (
                    :id, :store_id, 'default', 'AUTO_CONTROL', 'ACTIVE',
                    24.0, 27.0, 25.5,
                    0.5, 300
                )
                """
            ),
            {"id": str(POLICY_ID), "store_id": str(STORE_ID)},
        )
        # 물건이 먼저다 — 대장(`devices`)에 없는 MAC 은 배치 줄을 못 만든다(20260813_0001).
        seed_devices(conn, (f"93:{str(HUB_ID)[-8:]}", "HUB"))
        conn.execute(
            text(
                """
                insert into hubs (id, store_id, name, mac_address, firmware_version, status, last_seen_at)
                values (:id, :store_id, 'TG193 허브', :mac, '1.0.0', 'ONLINE', now())
                """
            ),
            {"id": str(HUB_ID), "store_id": str(STORE_ID), "mac": f"93:{str(HUB_ID)[-8:]}"},
        )
        # 존 하나를 열고 에어컨 하나만 건다 — 배정/미배정이 한 매장에 함께 있어야
        # 스냅샷의 `zone_id` 가 실린 것인지 전부 같은 값인지가 갈린다.
        conn.execute(
            text(
                """
                insert into zones (id, store_id, name, status)
                values (:id, :store_id, 'TG193 존', 'ACTIVE')
                """
            ),
            {"id": str(ZONE_ID), "store_id": str(STORE_ID)},
        )
        for aircon_id, name, zone_id in (
            (AIRCON_1_ID, "1층 홀", ZONE_ID),
            (AIRCON_2_ID, "2층 창가", None),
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
        for node_id, aircon_id in (
            (NODE_1_ID, AIRCON_1_ID),
            (NODE_2_ID, AIRCON_2_ID),
            (UNPAIRED_NODE_ID, None),
        ):
            seed_devices(conn, (f"93:{str(node_id)[-8:]}", "SENSOR_NODE"))
            conn.execute(
                text(
                    """
                    insert into nodes (id, aircon_id, hub_id, mac_address, node_type, firmware_version, status, last_seen_at)
                    values (:id, :aircon_id, :hub_id, :mac, 'SENSOR_NODE', '1.0.0', 'ONLINE', now())
                    """
                ),
                {
                    "id": str(node_id),
                    "aircon_id": str(aircon_id) if aircon_id else None,
                    "hub_id": str(HUB_ID),
                    "mac": f"93:{str(node_id)[-8:]}",
                },
            )


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                delete from sensor_readings
                where node_id in (select id from nodes where hub_id = :hub_id)
                """
            ),
            {"hub_id": str(HUB_ID)},
        )
        conn.execute(text("delete from nodes where hub_id = :hub_id"), {"hub_id": str(HUB_ID)})
        conn.execute(text("delete from hubs where id = :id"), {"id": str(HUB_ID)})
        # 배치 줄을 지운 뒤 대장 줄 — FK 방향이 그렇다. 이 파일이 심는 MAC 은 `93:` 로 시작한다.
        conn.execute(
            text(
                """
                delete from devices d
                where d.mac_address like '93:%'
                  and not exists (select 1 from hubs h where h.mac_address = d.mac_address)
                  and not exists (select 1 from nodes n where n.mac_address = d.mac_address)
                """
            )
        )
        conn.execute(text("delete from control_policies where store_id = :id"), {"id": str(STORE_ID)})
        conn.execute(text("delete from aircons where store_id = :id"), {"id": str(STORE_ID)})
        # 존은 에어컨이 참조하므로 그 뒤다(`aircons.zone_id` FK).
        conn.execute(text("delete from zones where store_id = :id"), {"id": str(STORE_ID)})
        conn.execute(text("delete from stores where id = :id"), {"id": str(STORE_ID)})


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


def _build_client() -> TestClient:
    """실 Postgres 조회 구현 + 실 usecase, 인증만 오버라이드 — 라우터/DTO 경로 그대로 검증."""
    app = FastAPI()
    app.include_router(api_v1_router)
    app.dependency_overrides[get_current_session] = lambda: MobileSession(
        member_id=str(uuid4()),
        store_id=str(STORE_ID),
        store_role="owner",
    )
    app.dependency_overrides[get_mobile_home_usecase] = lambda: GetMobileHomeUsecase(
        PostgresStoreQueries(sessionmaker(_make_engine())),
        PostgresInsightsQueries(sessionmaker(_make_engine())),
        SavingsEstimateService(),
    )
    return TestClient(app)


def test_에어컨_스냅샷이_배정_구역을_실어_온다(engine):
    """조회 투영에 칸만 늘고 조립이 안 따라오면 여기가 빨개진다 — 값이 전부 None 이 된다.

    구역 대표 온도(`ListZonesUsecase`)가 이 결과를 구역으로 묶으므로, 실물이 `zone_id` 를
    실제로 실어 오는지가 그 화면의 전제다.
    """
    _insert_reading(engine, NODE_1_ID, temperature=25.5, minutes_ago=2)

    snapshots = PostgresStoreQueries(sessionmaker(_make_engine())).list_store_aircon_snapshots(str(STORE_ID))

    assert [(s.aircon_name, s.zone_id) for s in snapshots] == [
        ("1층 홀", str(ZONE_ID)),
        ("2층 창가", None),
    ]


def test_mobile_home_returns_a_tile_per_aircon(engine):
    """GET /mobile/home — 에어컨별 배열: 이름·최신 온도, 리딩 없는 에어컨은 comfort 'unknown'."""
    _insert_reading(engine, NODE_1_ID, temperature=25.5, minutes_ago=2)

    response = _build_client().get("/api/v1/mobile/home")

    assert response.status_code == 200
    aircons = response.json()["data"]["aircons"]
    assert [(a["name"], a["temperature_c"]) for a in aircons] == [
        ("1층 홀", 25.5),
        ("2층 창가", None),
    ]
    assert aircons[0]["id"] == str(AIRCON_1_ID)
    assert aircons[0]["comfort_status"] == "comfortable"
    assert aircons[0]["humidity_percent"] == 50.0
    assert aircons[0]["last_sensor_seen_at"] is not None
    assert aircons[1]["comfort_status"] == "unknown"
    assert aircons[1]["last_sensor_seen_at"] is None


def test_mobile_home_headline_uses_paired_reading_not_newer_unpaired(engine):
    """TG-193 #1: 언페어 노드 리딩이 더 신선해도 헤드라인 온도는 에어컨(노드 페어링)에서 온다.

    미페어 센서가 화면 대표 온도를 끌고 가서 에어컨 타일과 어긋나는 것을 막는다.
    단 freshness/last_seen 은 hub-path라 '센서가 살아있다'는 신호는 언페어 리딩으로도 유지된다.
    """
    _insert_reading(engine, NODE_1_ID, temperature=25.5, minutes_ago=5)
    _insert_reading(
        engine,
        UNPAIRED_NODE_ID,
        temperature=99.9,
        minutes_ago=1,
    )  # 더 신선하지만 언페어

    data = _build_client().get("/api/v1/mobile/home").json()["data"]

    assert [a["temperature_c"] for a in data["aircons"]] == [25.5, None]  # 언페어는 목록에 없음
    # 헤드라인은 최신 언페어 99.9가 아니라 최신 에어컨 25.5
    assert data["sensor_status"]["temperature_c"] == 25.5
    # freshness는 hub-path(언페어 포함 최신)라 fresh 유지
    assert data["freshness"]["status"] == "fresh"


def test_mobile_home_aircon_uses_latest_reading_across_duplicate_nodes(engine):
    """같은 에어컨에 (OFFLINE 교체 등으로) SENSOR_NODE가 중복돼도 에어컨 온도는 최신 리딩 1개."""
    duplicate_node_id = uuid4()
    with engine.begin() as conn:
        seed_devices(conn, (f"93:{str(duplicate_node_id)[-8:]}", "SENSOR_NODE"))
        conn.execute(
            text(
                """
                insert into nodes (id, aircon_id, hub_id, mac_address, node_type, firmware_version, status, last_seen_at)
                values (:id, :aircon_id, :hub_id, :mac, 'SENSOR_NODE', '1.0.0', 'OFFLINE', now())
                """
            ),
            {
                "id": str(duplicate_node_id),
                "aircon_id": str(AIRCON_1_ID),
                "hub_id": str(HUB_ID),
                "mac": f"93:{str(duplicate_node_id)[-8:]}",
            },
        )
    _insert_reading(engine, duplicate_node_id, temperature=20.0, minutes_ago=30)
    _insert_reading(engine, NODE_1_ID, temperature=26.5, minutes_ago=1)

    data = _build_client().get("/api/v1/mobile/home").json()["data"]

    aircon_1 = next(a for a in data["aircons"] if a["id"] == str(AIRCON_1_ID))
    assert aircon_1["temperature_c"] == 26.5


def test_mobile_home_aircon_hides_stale_reading(engine):
    """마지막 수신이 10분 이상 지난 에어컨은 온도/습도 null(`--`) + comfort 'unknown'.

    끊긴 에어컨의 과거 리딩이 현재 온도로 위장되는 것을 막는다. 에어컨이 전부 stale이면
    헤드라인(sensor_status)도 null. last_sensor_seen_at은 사실이므로 그대로 노출.
    """
    _insert_reading(engine, NODE_1_ID, temperature=21.3, minutes_ago=30)

    data = _build_client().get("/api/v1/mobile/home").json()["data"]

    aircon_1 = next(a for a in data["aircons"] if a["id"] == str(AIRCON_1_ID))
    assert aircon_1["temperature_c"] is None
    assert aircon_1["humidity_percent"] is None
    assert aircon_1["comfort_status"] == "unknown"
    assert aircon_1["last_sensor_seen_at"] is not None
    assert data["sensor_status"]["temperature_c"] is None
    assert data["comfort"]["status"] == "unknown"
