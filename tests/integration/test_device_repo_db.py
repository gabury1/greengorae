"""device_repo 실 DB 통합 테스트.

FakeEngine 단위 테스트는 SQL 문자열을 기록만 하므로 실제 SQL 문법/FK 오류를
잡지 못한다 (스모크에서 500 두 건이 그렇게 새어나갔다). 이 테스트는 로컬
Postgres(compose)가 떠 있을 때만 실행되고, 없으면 skip된다.
"""

from __future__ import annotations

from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, text

from app.core.adapters.outbound.device_repo import DeviceRepositoryImpl

DB_URL = "postgresql+psycopg://tempio:tempio@localhost:5432/tempio"

STORE_ID = UUID("019700ff-0000-7000-8000-0000000000a1")
HUB_ID = UUID("019700ff-0000-7000-8000-0000000000b1")
SENSOR_NODE_ID = UUID("019700ff-0000-7000-8000-0000000000c1")
MEMBER_ID = UUID("019700ff-0000-7000-8000-0000000000d1")


def _make_engine():
    engine = create_engine(DB_URL)
    try:
        with engine.connect() as conn:
            conn.execute(text("select 1"))
    except Exception:
        pytest.skip("local postgres unavailable")
    return engine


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
                values (:id, '통합테스트 매장', '주소', '지역', 'CAFE', 'ACTIVE')
                """
            ),
            {"id": str(STORE_ID)},
        )
        conn.execute(
            text(
                """
                insert into members (id, email, name, oauth_provider, oauth_subject, is_platform_admin)
                values (:id, 'it@test.local', '테스트', 'google', :subject, true)
                """
            ),
            {"id": str(MEMBER_ID), "subject": f"it-{MEMBER_ID}"},
        )
        conn.execute(
            text(
                """
                insert into hubs (id, store_id, name, mac_address, firmware_version, status)
                values (:id, :store_id, 'IT 허브', :mac, '1.0.0', 'ONLINE')
                """
            ),
            {"id": str(HUB_ID), "store_id": str(STORE_ID), "mac": f"IT:{str(HUB_ID)[-8:]}"},
        )
        conn.execute(
            text(
                """
                insert into nodes (id, aircon_id, hub_id, mac_address, node_type, firmware_version, status)
                values (:id, null, :hub_id, :mac, 'SENSOR_NODE', '1.0.0', 'ONLINE')
                """
            ),
            {"id": str(SENSOR_NODE_ID), "hub_id": str(HUB_ID), "mac": f"IT:{str(SENSOR_NODE_ID)[-8:]}"},
        )


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                delete from device_commands
                where aircon_id in (select id from aircons where store_id = :store_id)
                   or node_id = :node_id or hub_id = :hub_id
                """
            ),
            {"store_id": str(STORE_ID), "node_id": str(SENSOR_NODE_ID), "hub_id": str(HUB_ID)},
        )
        conn.execute(text("delete from control_decisions where store_id = :id"), {"id": str(STORE_ID)})
        conn.execute(text("delete from dashboard_ac_control_requests where store_id = :id"), {"id": str(STORE_ID)})
        conn.execute(text("delete from control_policies where store_id = :id"), {"id": str(STORE_ID)})
        conn.execute(text("update nodes set aircon_id = null where id = :id"), {"id": str(SENSOR_NODE_ID)})
        conn.execute(text("delete from aircons where store_id = :id"), {"id": str(STORE_ID)})
        conn.execute(text("delete from nodes where id = :id"), {"id": str(SENSOR_NODE_ID)})
        conn.execute(text("delete from hubs where id = :id"), {"id": str(HUB_ID)})
        conn.execute(text("delete from members where id = :id"), {"id": str(MEMBER_ID)})
        conn.execute(text("delete from stores where id = :id"), {"id": str(STORE_ID)})


def _create_aircon(repo) -> UUID:
    aircon = repo.insert_aircon(
        store_id=STORE_ID,
        name=f"IT 에어컨 {uuid4().hex[:6]}",
        brand="WINIA",
        protocol="TCL112AC",
        rated_kw=Decimal("2.5"),
        model=None,
        install_location=None,
    )
    return aircon.id


def test_find_aircons_with_nodes_returns_paired_nodes(engine):
    """버그 #1: 에어컨 1개 이상 + 노드 페어링 상태에서 SQL 캐스트 오류로 500."""
    repo = DeviceRepositoryImpl(engine)
    aircon_id = _create_aircon(repo)
    with engine.begin() as conn:
        conn.execute(
            text("update nodes set aircon_id = :aircon_id where id = :id"),
            {"aircon_id": str(aircon_id), "id": str(SENSOR_NODE_ID)},
        )

    result = repo.find_aircons_with_nodes(STORE_ID)

    assert len(result) == 1
    assert result[0].aircon.id == aircon_id
    assert result[0].sensor_node is not None
    assert result[0].sensor_node.id == SENSOR_NODE_ID


def test_delete_aircon_with_command_history(engine):
    """버그 #2: 명령 이력이 있는 에어컨 hard delete 시 FK 위반으로 500.

    합의된 의미론(dashboard-api.md): 노드 해제 후 에어컨 레코드 hard delete.
    제어 흔적(명령/판단/정책/요청)도 함께 삭제되어야 한다.
    """
    repo = DeviceRepositoryImpl(engine)
    aircon_id = _create_aircon(repo)
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into device_commands (id, aircon_id, member_id, command_type, payload, source, status)
                values (:id, :aircon_id, :member_id, 'IR_SEND', '{"power": "ON"}', 'MANUAL', 'PENDING')
                """
            ),
            {"id": str(uuid4()), "aircon_id": str(aircon_id), "member_id": str(MEMBER_ID)},
        )

    deleted = repo.delete_aircon(aircon_id)

    assert deleted is True
    with engine.connect() as conn:
        remaining_aircon = conn.execute(
            text("select count(*) from aircons where id = :id"), {"id": str(aircon_id)}
        ).scalar_one()
        remaining_commands = conn.execute(
            text("select count(*) from device_commands where aircon_id = :id"), {"id": str(aircon_id)}
        ).scalar_one()
    assert remaining_aircon == 0
    assert remaining_commands == 0
