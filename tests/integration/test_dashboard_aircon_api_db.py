"""대시보드 에어컨 API — 실 DB·실 라우터로 **오늘의 계약**을 못박는다.

여기가 재는 것은 "바람직한 동작"이 아니라 **관측 가능한 현행 계약**이다. 관대함
(목록 밖 protocol·공백 이름이 통과하고 원값 그대로 저장되는 것)을 재는 테스트가 0건이라,
2026-07-31 리팩터(`8a4a7c9`)가 생성 경로를 조용히 좁혔는데도 1202건이 전부 초록이었다.
그 구멍을 메우는 자리다 — 저장값까지 봐야 잡히므로 Fake 가 아니라 실 DB 로 잰다.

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

from app.common.dependencies import (
    get_create_aircon_usecase,
    get_dashboard_admin_session,
    get_delete_aircon_usecase,
    get_update_aircon_usecase,
)
from app.common.error import DeviceErrorCode
from app.common.error.error_handler import register_error_handlers
from app.core.adapters.inbound.dashboard_router import dashboard_router
from app.core.adapters.outbound.persistence.repositories.postgres_aircon_repository import (
    PostgresAirconRepository,
)
from app.core.adapters.outbound.persistence.queries.postgres_device_queries import PostgresDeviceQueries
from app.core.adapters.outbound.persistence.queries.postgres_store_queries import (
    PostgresStoreQueries,
)
from app.core.application.device.aircon.create_aircon_usecase import CreateAirconUsecase
from app.core.application.device.aircon.delete_aircon_usecase import DeleteAirconUsecase
from app.core.application.device.aircon.update_aircon_usecase import UpdateAirconUsecase
from app.core.domain.services.device.aircon_service import AirconService
from app.core.ports.external.dashboard_auth import DashboardSession

from tests.integration.conftest import make_integration_engine, purge_devices, seed_devices


from tests.integration.conftest import DB_URL

STORE_ID = UUID("019700ff-0000-7000-8000-0000000000e1")
MEMBER_ID = UUID("019700ff-0000-7000-8000-0000000000e2")
# DELETE 응답의 `unpaired_nodes` 를 실값으로 재려면 매장에 허브·노드가 있어야 한다.
HUB_ID = UUID("019700ff-0000-7000-8000-0000000000e3")
SENSOR_NODE_ID = UUID("019700ff-0000-7000-8000-0000000000e4")
IR_NODE_ID = UUID("019700ff-0000-7000-8000-0000000000e5")

# 프로덕션 `aircons.protocol` 에 실제로 저장돼 있는 목록 밖 값(2026-07-30 실측).
# 지어낸 문자열이 아니라 실물이라는 것이 이 테스트의 무게다 — FE 가 이 값으로 재등록하면
# 검증을 켜는 순간 막힌다.
UNLISTED_PROTOCOL = "TCL112AC123231312123"

SESSION = DashboardSession(
    member_id=str(MEMBER_ID),
    email="aircon-api@test.local",
    is_platform_admin=True,
)


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "update nodes set aircon_id = null "
                "where aircon_id in (select id from aircons where store_id = :s)"
            ),
            {"s": str(STORE_ID)},
        )
        conn.execute(text("delete from aircons where store_id = :s"), {"s": str(STORE_ID)})
        # 노드는 허브보다 먼저 — fk_nodes_hub_id_hubs.
        conn.execute(text("delete from nodes where hub_id = :h"), {"h": str(HUB_ID)})
        conn.execute(text("delete from hubs where id = :h"), {"h": str(HUB_ID)})
        # 배치 줄을 지운 뒤 대장 줄 — FK 방향이 그렇다.
        purge_devices(
            conn,
            f"AC:{str(HUB_ID)[-8:]}",
            f"AC:N:{str(SENSOR_NODE_ID)[-6:]}",
            f"AC:N:{str(IR_NODE_ID)[-6:]}",
        )
        conn.execute(text("delete from control_policies where store_id = :s"), {"s": str(STORE_ID)})
        conn.execute(text("delete from memberships where store_id = :s"), {"s": str(STORE_ID)})
        conn.execute(text("delete from stores where id = :s"), {"s": str(STORE_ID)})


def _seed(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "insert into stores (id, name, address, region, store_type, status) "
                "values (:id, '에어컨 API 테스트 매장', '주소', '지역', 'CAFE', 'ACTIVE')"
            ),
            {"id": str(STORE_ID)},
        )
        # 물건이 먼저다 — 대장(`devices`)에 없는 MAC 은 배치 줄을 못 만든다(20260813_0001).
        seed_devices(
            conn,
            (f"AC:{str(HUB_ID)[-8:]}", "HUB"),
            (f"AC:N:{str(SENSOR_NODE_ID)[-6:]}", "SENSOR_NODE"),
            (f"AC:N:{str(IR_NODE_ID)[-6:]}", "IR_NODE"),
        )
        conn.execute(
            text(
                "insert into hubs (id, store_id, name, mac_address, firmware_version, status) "
                "values (:id, :store_id, '에어컨 API 허브', :mac, '1.0.0', 'ONLINE')"
            ),
            {"id": str(HUB_ID), "store_id": str(STORE_ID), "mac": f"AC:{str(HUB_ID)[-8:]}"},
        )
        for node_id, node_type in ((SENSOR_NODE_ID, "SENSOR_NODE"), (IR_NODE_ID, "IR_NODE")):
            conn.execute(
                text(
                    "insert into nodes (id, aircon_id, hub_id, mac_address, node_type, "
                    "firmware_version, status) "
                    "values (:id, null, :hub_id, :mac, :node_type, '1.0.0', 'ONLINE')"
                ),
                {
                    "id": str(node_id),
                    "hub_id": str(HUB_ID),
                    "mac": f"AC:N:{str(node_id)[-6:]}",
                    "node_type": node_type,
                },
            )


@pytest.fixture()
def db_client():
    engine = make_integration_engine(DB_URL)
    _cleanup(engine)
    _seed(engine)

    factory = sessionmaker(engine)
    service = AirconService(
        PostgresAirconRepository(factory),
        PostgresDeviceQueries(factory),
        # 매장 선행 검증은 정본이 아니라 **조회 포트**를 탄다(`StoreQueries.exists`) —
        # 목적이 "FK 위반 500 대신 404" 뿐이라 엔티티를 세우면 손해다.
        PostgresStoreQueries(factory),
    )

    app = FastAPI()
    register_error_handlers(app)
    app.include_router(dashboard_router, prefix="/api/v1")
    app.dependency_overrides[get_dashboard_admin_session] = lambda: SESSION
    app.dependency_overrides[get_create_aircon_usecase] = lambda: CreateAirconUsecase(service)
    app.dependency_overrides[get_update_aircon_usecase] = lambda: UpdateAirconUsecase(service)
    app.dependency_overrides[get_delete_aircon_usecase] = lambda: DeleteAirconUsecase(service)

    with TestClient(app) as client:
        yield client, engine

    _cleanup(engine)
    engine.dispose()


def _post(client, **payload):
    return client.post(f"/api/v1/dashboard/stores/{STORE_ID}/aircons", json=payload)


def _stored(engine, aircon_id: str) -> dict:
    """`aircons` 한 행을 어댑터를 안 거치고 읽는다 — 응답이 아니라 **저장값**을 봐야 한다."""
    with engine.connect() as conn:
        return dict(
            conn.execute(text("select * from aircons where id = :i"), {"i": aircon_id}).mappings().one()
        )


# ---------------------------------------------------------------------------
# 생성 경로의 관대함 — 조이는 것은 별건이다
# ---------------------------------------------------------------------------


def test_create_accepts_a_protocol_outside_the_supported_list(db_client):
    """목록 밖 protocol 로 생성이 성공하고, 그 값이 **그대로** 저장된다.

    NOTE **이건 바람직한 상태가 아니라 현행 계약이다.** 조이려면 별건으로 —
    FE 영향과 프로덕션에 이미 저장된 값을 함께 판단해야 한다(백로그 F-15).
    프로덕션에 `TCL112AC123231312123` 이 실재하므로(2026-07-30 실측), 여기를 막으면
    그 에어컨을 지웠다 다시 만드는 경로가 죽는다.

    이 테스트가 빨개진다 = 누가 생성 경로에 protocol 검증을 (다시) 켰다는 뜻이다.
    끄는 게 아니라 **은수 결정을 먼저 받아라**.
    """
    client, engine = db_client

    res = _post(client, name="목록밖", brand="TCL", protocol=UNLISTED_PROTOCOL, rated_kw="2.5")

    assert res.status_code == 200, res.json()
    assert res.json()["data"]["protocol"] == UNLISTED_PROTOCOL
    assert _stored(engine, res.json()["data"]["id"])["protocol"] == UNLISTED_PROTOCOL


def test_create_accepts_a_blank_name_and_stores_the_blanks_verbatim(db_client):
    """공백뿐인 name 으로 생성이 성공하고, 공백이 **그대로** 저장된다.

    NOTE **이건 바람직한 상태가 아니라 현행 계약이다.** 조이려면 별건으로 —
    FE 영향과 프로덕션에 이미 저장된 값을 함께 판단해야 한다(백로그 F-15).

    `brand` 도 같은 계약이라 한 요청에서 함께 잰다. 상한(100자)은 여기 없다 —
    그건 채널 DTO(`CreateAirconRequest`)가 422 로 지고 있고 리팩터 전후로 안 바뀌었다.
    """
    client, engine = db_client

    res = _post(client, name="   ", brand="  ", protocol="TCL112AC", rated_kw="2.5")

    assert res.status_code == 200, res.json()
    row = _stored(engine, res.json()["data"]["id"])
    assert row["name"] == "   "
    assert row["brand"] == "  "


def test_create_does_not_trim_surrounding_whitespace(db_client):
    """앞뒤 공백이 다듬어지지 않는다 — 보낸 문자열이 그대로 저장된다.

    NOTE **이건 바람직한 상태가 아니라 현행 계약이다.** 조이려면 별건으로 —
    FE 영향과 프로덕션에 이미 저장된 값을 함께 판단해야 한다(백로그 F-15).

    trim 은 "값을 안 막으니 안전하다"고 넘기기 쉽지만 **저장값을 바꾸는 변경**이다.
    `name` 은 `uq_aircons_store_id_name` 의 일부라, 다듬느냐 마느냐로 같은 요청이
    409 가 되기도 하고 안 되기도 한다. `model`·`install_location` 은 공백뿐일 때
    `null` 로 접히지 않는 것까지 함께 잰다(리팩터가 그걸 접었다).
    """
    client, engine = db_client

    res = _post(
        client,
        name="  홀  ",
        brand="  LG  ",
        protocol="TCL112AC",
        rated_kw="2.5",
        model="  ",
        install_location="  ",
    )

    assert res.status_code == 200, res.json()
    row = _stored(engine, res.json()["data"]["id"])
    assert row["name"] == "  홀  "
    assert row["brand"] == "  LG  "
    assert row["model"] == "  "
    assert row["install_location"] == "  "


# ---------------------------------------------------------------------------
# 무변경 PATCH — 시각이 안 돈다
# ---------------------------------------------------------------------------


def test_no_op_patch_leaves_updated_at_untouched(db_client):
    """값이 그대로인 PATCH 는 200 이고 `updated_at` 이 **안 움직인다**.

    **은수 결정 2026-07-31: 안 바뀌었는데 바뀐 시각이 도는 것은 이력을 흐린다.**
    리팩터 전에는 이 요청이 `updated_at` 을 올렸다(실측). 지금 안 올리는 것이 확정 동작이다.

    저장소 층에도 짝이 있지만(`test_postgres_device_repositories_db` 의
    `test_update_with_no_actual_change_is_a_successful_no_op`) 그건 콜백을 직접 먹인다.
    여기는 **HTTP PATCH 로 들어와** 라우터·DTO·usecase 를 다 거친 뒤에도 시각이 서는지를
    본다 — 어느 층이 몰래 `now()` 를 찍으면 저 테스트는 통과하고 이 테스트만 빨개진다.
    """
    client, engine = db_client

    created = _post(client, name="원래이름", brand="TCL", protocol="TCL112AC", rated_kw="2.5")
    assert created.status_code == 200, created.json()
    aircon_id = created.json()["data"]["id"]
    before = _stored(engine, aircon_id)

    res = client.patch(
        f"/api/v1/dashboard/stores/{STORE_ID}/aircons/{aircon_id}",
        json={"name": "원래이름"},
    )

    assert res.status_code == 200, res.json()
    after = _stored(engine, aircon_id)
    assert after["updated_at"] == before["updated_at"]
    # 행 전체가 안 움직였는지까지 본다 — `updated_at` 만 재면 다른 컬럼이 도는 것을 놓친다.
    assert after == before


# ---------------------------------------------------------------------------
# DELETE — 해제된 노드 수가 응답 본문까지 온전히 간다
# ---------------------------------------------------------------------------


def test_delete_returns_the_unpaired_node_count_in_the_body(db_client):
    """`AirconRepository.delete` 의 `-> int` 가 `{"unpaired_nodes": n}` 으로 그대로 나간다.

    저장소 층 짝(`test_postgres_device_repositories_db` 의
    `test_delete_returns_the_number_of_unpaired_nodes`)은 반환값까지만 본다.
    여기는 **HTTP DELETE 로 들어와** 라우터·usecase·서비스를 다 거친 뒤에도 그 수가
    살아 있는지를 본다 — 중간 층 하나가 `-> None` 으로 바뀌면 저기는 통과하고 여기만
    빨개진다. wire 스냅샷(`dashboard_delete_aircon.json`)은 usecase 를 스텁으로 박아
    두므로 이 구간을 못 잰다.
    """
    client, engine = db_client

    created = _post(client, name="폐기대상", brand="TCL", protocol="TCL112AC", rated_kw="2.5")
    assert created.status_code == 200, created.json()
    aircon_id = created.json()["data"]["id"]
    with engine.begin() as conn:
        conn.execute(
            text("update nodes set aircon_id = :a where id in (:s, :i)"),
            {"a": aircon_id, "s": str(SENSOR_NODE_ID), "i": str(IR_NODE_ID)},
        )

    res = client.delete(f"/api/v1/dashboard/stores/{STORE_ID}/aircons/{aircon_id}")

    assert res.status_code == 200, res.json()
    assert res.json()["data"] == {"unpaired_nodes": 2}
    with engine.connect() as conn:
        remaining = conn.execute(
            text("select count(*) from aircons where id = :i"), {"i": aircon_id}
        ).scalar_one()
        surviving_nodes = conn.execute(
            text("select count(*) from nodes where id in (:s, :i) and aircon_id is null"),
            {"s": str(SENSOR_NODE_ID), "i": str(IR_NODE_ID)},
        ).scalar_one()
    assert remaining == 0
    assert surviving_nodes == 2


def test_delete_of_another_stores_aircon_is_404_and_keeps_the_row(db_client):
    """cross-tenant DELETE 는 404 고 행이 남는다 — 경계가 삭제 문장 안에 있다."""
    client, engine = db_client

    created = _post(client, name="남의매장꺼", brand="TCL", protocol="TCL112AC", rated_kw="2.5")
    assert created.status_code == 200, created.json()
    aircon_id = created.json()["data"]["id"]

    res = client.delete(f"/api/v1/dashboard/stores/{uuid4()}/aircons/{aircon_id}")

    assert res.status_code == 404, res.json()
    assert res.json()["code"] == DeviceErrorCode.AIRCON_NOT_FOUND.name
    assert _stored(engine, aircon_id)["id"] == UUID(aircon_id)
