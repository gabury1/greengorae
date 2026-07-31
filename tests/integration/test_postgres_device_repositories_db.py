"""정본 device 저장소(aircon·hub) 실 DB 통합 테스트.

FakeEngine 단위 테스트는 SQL 문자열을 기록만 하므로 실제 SQL 문법/FK 오류를
잡지 못한다 (스모크에서 500 두 건이 그렇게 새어나갔다). 이 테스트는 로컬
Postgres(compose)가 떠 있을 때만 실행 — 없으면 skip.
가드 계약(스킵/실패 조건)은 `tests/integration/conftest.py` 한 곳에 있다.
"""

from __future__ import annotations

from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.core.adapters.outbound.persistence.postgres_device_queries import PostgresDeviceQueries
from app.core.adapters.outbound.persistence.postgres_aircon_repository import PostgresAirconRepository
from app.core.adapters.outbound.persistence.postgres_hub_repository import PostgresHubRepository
from app.core.domain.models.device.enums.device_status import DeviceStatus

from tests.integration.conftest import make_integration_engine


DB_URL = "postgresql+psycopg://tempio:tempio@localhost:5432/tempio"

STORE_ID = UUID("019700ff-0000-7000-8000-0000000000a1")
HUB_ID = UUID("019700ff-0000-7000-8000-0000000000b1")
SENSOR_NODE_ID = UUID("019700ff-0000-7000-8000-0000000000c1")
MEMBER_ID = UUID("019700ff-0000-7000-8000-0000000000d1")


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
        conn.execute(text("delete from control_policies where store_id = :id"), {"id": str(STORE_ID)})
        # 이 파일은 SENSOR_NODE 말고 IR_NODE도 페어링한다 — 매장 에어컨에 물린 노드를
        # 전부 unpair 해야 aircons 삭제가 fk_nodes_aircon_id_aircons에 걸리지 않는다.
        conn.execute(
            text(
                """
                update nodes set aircon_id = null
                where aircon_id in (select id from aircons where store_id = :id)
                """
            ),
            {"id": str(STORE_ID)},
        )
        conn.execute(text("delete from aircons where store_id = :id"), {"id": str(STORE_ID)})
        # 허브 소속 노드도 전부 제거 — 앞선 실패가 남긴 잔재 노드가 있으면
        # hubs 삭제가 fk_nodes_hub_id_hubs에 걸린다.
        conn.execute(
            text("delete from nodes where hub_id = :hub_id or id = :node_id"),
            {"hub_id": str(HUB_ID), "node_id": str(SENSOR_NODE_ID)},
        )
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
    repo = PostgresAirconRepository(sessionmaker(engine))
    aircon_id = _create_aircon(repo)
    with engine.begin() as conn:
        conn.execute(
            text("update nodes set aircon_id = :aircon_id where id = :id"),
            {"aircon_id": str(aircon_id), "id": str(SENSOR_NODE_ID)},
        )

    result = PostgresDeviceQueries(sessionmaker(engine)).find_aircons_with_nodes(STORE_ID)

    assert len(result) == 1
    assert result[0].aircon.id == aircon_id
    assert result[0].sensor_node is not None
    assert result[0].sensor_node.id == SENSOR_NODE_ID


def test_manual_control_target_carries_macs(engine):
    """타깃은 FK용 UUID와 MQTT용 MAC을 모두 가진다 — MAC 누락 시 발행 불가."""
    from app.core.adapters.outbound.persistence.postgres_device_command_queries import (
        PostgresDeviceCommandQueries,
    )

    repo = PostgresAirconRepository(sessionmaker(engine))
    aircon_id = _create_aircon(repo)
    ir_node_id = uuid4()
    ir_mac = f"IT:IR:{str(ir_node_id)[-6:]}"
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into nodes (id, aircon_id, hub_id, mac_address, node_type, firmware_version, status)
                values (:id, :aircon_id, :hub_id, :mac, 'IR_NODE', '1.0.0', 'ONLINE')
                """
            ),
            {"id": str(ir_node_id), "aircon_id": str(aircon_id), "hub_id": str(HUB_ID), "mac": ir_mac},
        )

    target = PostgresDeviceCommandQueries(sessionmaker(engine)).get_dashboard_manual_control_target(
        str(STORE_ID), str(aircon_id)
    )

    with engine.begin() as conn:  # cleanup용 IR 노드 제거
        conn.execute(text("delete from nodes where id = :id"), {"id": str(ir_node_id)})
    assert target is not None
    assert target.hub_mac == f"IT:{str(HUB_ID)[-8:]}"
    assert target.ir_node_mac == ir_mac
    assert target.hub_id != target.hub_mac  # UUID와 MAC은 별개 필드


def test_update_device_command_ack_matches_by_hub_mac(engine):
    """MQTT ACK는 허브 MAC으로 도착한다 — device_commands.hub_id(UUID)와
    직접 비교하면 영원히 매칭되지 않는다. MAC→UUID 변환 매칭 검증."""
    from app.core.adapters.outbound.persistence.postgres_device_command_repository import (
        PostgresDeviceCommandRepository,
    )

    repo = PostgresAirconRepository(sessionmaker(engine))
    aircon_id = _create_aircon(repo)
    command_id = uuid4()
    hub_mac = f"IT:{str(HUB_ID)[-8:]}"
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into device_commands (id, aircon_id, hub_id, member_id, command_type, payload, source, status, sent_at)
                values (:id, :aircon_id, :hub_id, :member_id, 'IR_SEND',
                        '{"power": "ON", "mqtt_cmd_id": "77"}', 'MANUAL', 'SENT', now())
                """
            ),
            {
                "id": str(command_id),
                "aircon_id": str(aircon_id),
                "hub_id": str(HUB_ID),
                "member_id": str(MEMBER_ID),
            },
        )

    pg_repo = PostgresDeviceCommandRepository(sessionmaker(engine))
    pg_repo.update_device_command_ack(hub_mac, 77, True)

    with engine.connect() as conn:
        status = conn.execute(
            text("select status from device_commands where id = :id"), {"id": str(command_id)}
        ).scalar_one()
    assert status == "ACKED"


def test_insert_aircon_duplicate_name_raises_409_via_real_unique_violation(engine):
    """BE4: 실 uq_aircons_store_id_name 위반 경유 — 같은 매장 같은 이름 2회 등록 시
    IntegrityError가 도메인 예외(DASHBOARD_AIRCON_NAME_TAKEN, 409)로 변환된다."""
    from app.common.error import AppException, DeviceErrorCode

    repo = PostgresAirconRepository(sessionmaker(engine))
    name = f"IT 중복이름 {uuid4().hex[:6]}"
    repo.insert_aircon(STORE_ID, name, "WINIA", "TCL112AC", Decimal("2.5"))

    with pytest.raises(AppException) as exc_info:
        repo.insert_aircon(STORE_ID, name, "WINIA", "TCL112AC", Decimal("2.5"))

    assert exc_info.value.error_code == DeviceErrorCode.DASHBOARD_AIRCON_NAME_TAKEN
    assert exc_info.value.status == 409
    assert name in exc_info.value.message


def test_update_aircon_duplicate_name_raises_409_via_real_unique_violation(engine):
    """TG-197: update 경로도 실 uq_aircons_store_id_name 위반 경유 — 다른 에어컨의
    이름으로 rename 시 IntegrityError가 409(DASHBOARD_AIRCON_NAME_TAKEN)로 변환된다.
    (unit은 FakeEngine 문자열 매칭만 검증 — 실 DB constraint명 드리프트를 못 잡는다.)"""
    from app.common.error import AppException, DeviceErrorCode

    repo = PostgresAirconRepository(sessionmaker(engine))
    taken_name = f"IT 선점이름 {uuid4().hex[:6]}"
    repo.insert_aircon(STORE_ID, taken_name, "WINIA", "TCL112AC", Decimal("2.5"))
    target = repo.insert_aircon(
        STORE_ID,
        f"IT 대상 {uuid4().hex[:6]}",
        "WINIA",
        "TCL112AC",
        Decimal("2.5"),
    )

    with pytest.raises(AppException) as exc_info:
        repo.update_aircon(STORE_ID, target.id, {"name": taken_name})

    assert exc_info.value.error_code == DeviceErrorCode.DASHBOARD_AIRCON_NAME_TAKEN
    assert exc_info.value.status == 409


def test_update_aircon_real_db_roundtrip(engine):
    """TG-197: 실 DB에서 부분 수정 라운드트립 — 제공 필드만 갱신, None clear 동작,
    updated_at 갱신, 미제공 필드(brand) 보존."""
    repo = PostgresAirconRepository(sessionmaker(engine))
    aircon_id = _create_aircon(repo)
    before = repo.find_aircon(STORE_ID, aircon_id)

    updated = repo.update_aircon(
        STORE_ID,
        aircon_id,
        {"name": "IT 수정됨", "model": "AP-2024", "install_location": None},
    )

    assert updated.name == "IT 수정됨"
    assert updated.model == "AP-2024"
    assert updated.install_location is None
    assert updated.brand == before.brand  # 미제공 필드 보존
    assert updated.updated_at >= before.updated_at
    persisted = repo.find_aircon(STORE_ID, aircon_id)
    assert persisted.name == "IT 수정됨"
    assert persisted.model == "AP-2024"


def test_update_aircon_wrong_store_scope_raises_404(engine):
    """TG-197 하드닝: UPDATE WHERE에 store_id까지 걸려 있어 타 매장 store_id로는
    실 DB에서도 한 행도 갱신되지 않고 404(DeviceErrorCode.AIRCON_NOT_FOUND)가 난다."""
    from app.common.error import AppException, DeviceErrorCode

    repo = PostgresAirconRepository(sessionmaker(engine))
    aircon_id = _create_aircon(repo)

    with pytest.raises(AppException) as exc_info:
        repo.update_aircon(uuid4(), aircon_id, {"name": "탈취 시도"})

    assert exc_info.value.error_code == DeviceErrorCode.AIRCON_NOT_FOUND
    persisted = repo.find_aircon(STORE_ID, aircon_id)
    assert persisted.name != "탈취 시도"  # 원본 무변경


def test_find_hubs_by_store_counts_owned_nodes(engine):
    """BE6: 허브 목록의 node_count가 항상 0이던 문제 — 노드 2개 소유 허브는 2."""
    repo = PostgresHubRepository(sessionmaker(engine))
    second_node_id = uuid4()
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into nodes (id, aircon_id, hub_id, mac_address, node_type, firmware_version, status)
                values (:id, null, :hub_id, :mac, 'IR_NODE', '1.0.0', 'ONLINE')
                """
            ),
            {"id": str(second_node_id), "hub_id": str(HUB_ID), "mac": f"IT:N2:{str(second_node_id)[-6:]}"},
        )

    try:
        hubs = repo.find_hubs_by_store(STORE_ID)
    finally:
        with engine.begin() as conn:
            conn.execute(text("delete from nodes where id = :id"), {"id": str(second_node_id)})

    hub = next(h for h in hubs if h.id == HUB_ID)
    assert hub.node_count == 2


def test_stale_node_displays_offline_without_db_mutation(engine):
    """BE7: last_seen 2분 전 ONLINE 노드 → 조회 시 OFFLINE 표시, DB status는 불변."""
    queries = PostgresDeviceQueries(sessionmaker(engine))
    with engine.begin() as conn:
        conn.execute(
            text("update nodes set last_seen_at = now() - interval '2 minutes' where id = :id"),
            {"id": str(SENSOR_NODE_ID)},
        )

    detail = queries.find_hub_with_nodes(STORE_ID, HUB_ID)

    node = next(n for n in detail.nodes if n.id == SENSOR_NODE_ID)
    assert node.status == "OFFLINE"
    with engine.connect() as conn:
        db_status = conn.execute(
            text("select status from nodes where id = :id"), {"id": str(SENSOR_NODE_ID)}
        ).scalar_one()
    assert db_status == "ONLINE"


def test_recently_seen_node_displays_online(engine):
    queries = PostgresDeviceQueries(sessionmaker(engine))
    with engine.begin() as conn:
        conn.execute(
            text("update nodes set last_seen_at = now() where id = :id"),
            {"id": str(SENSOR_NODE_ID)},
        )

    detail = queries.find_hub_with_nodes(STORE_ID, HUB_ID)

    node = next(n for n in detail.nodes if n.id == SENSOR_NODE_ID)
    assert node.status == "ONLINE"


def test_delete_aircon_with_command_history(engine):
    """버그 #2: 명령 이력이 있는 에어컨 hard delete 시 FK 위반으로 500.

    합의된 의미론(dashboard-api.md): 노드 해제 후 에어컨 레코드 hard delete.
    제어 흔적(명령/판단/정책/요청)도 함께 삭제되어야 한다.
    """
    repo = PostgresAirconRepository(sessionmaker(engine))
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


def test_find_hub_counts_owned_nodes(engine):
    """B-c: 허브 단건 조회도 목록과 동일하게 node_count 실값 — '단건=0' 불일치 제거."""
    repo = PostgresHubRepository(sessionmaker(engine))

    hub = repo.find_hub(STORE_ID, HUB_ID)

    assert hub is not None
    assert hub.node_count == 1  # seed: SENSOR_NODE 1개 소유


def test_upsert_hub_returns_node_count(engine):
    """B-c: 리포트 경유 upsert 응답에도 소속 노드 수가 채워진다."""
    repo = PostgresHubRepository(sessionmaker(engine))
    hub_mac = f"IT:{str(HUB_ID)[-8:]}"

    hub = repo.upsert_hub(
        hub_mac,
        name="IT 허브",
        firmware_version="1.0.0",
        status=DeviceStatus.ONLINE,
    )

    assert hub.id == HUB_ID
    assert hub.node_count == 1


def test_find_unregistered_hubs_counts_owned_nodes(engine):
    """B-c: 미등록 허브 목록에도 node_count 실값 (노드는 등록 전에도 리포트한다)."""
    from uuid import uuid4 as _uuid4

    repo = PostgresHubRepository(sessionmaker(engine))
    unreg_hub_id = _uuid4()
    unreg_node_id = _uuid4()
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into hubs (id, store_id, name, mac_address, firmware_version, status)
                values (:id, null, 'IT 미등록 허브', :mac, '1.0.0', 'ONLINE')
                """
            ),
            {"id": str(unreg_hub_id), "mac": f"IT:U:{str(unreg_hub_id)[-6:]}"},
        )
        conn.execute(
            text(
                """
                insert into nodes (id, aircon_id, hub_id, mac_address, node_type, firmware_version, status)
                values (:id, null, :hub_id, :mac, 'SENSOR_NODE', '1.0.0', 'ONLINE')
                """
            ),
            {
                "id": str(unreg_node_id),
                "hub_id": str(unreg_hub_id),
                "mac": f"IT:UN:{str(unreg_node_id)[-6:]}",
            },
        )

    try:
        hubs = repo.find_unregistered_hubs()
    finally:
        with engine.begin() as conn:
            conn.execute(text("delete from nodes where id = :id"), {"id": str(unreg_node_id)})
            conn.execute(text("delete from hubs where id = :id"), {"id": str(unreg_hub_id)})

    hub = next(h for h in hubs if h.id == unreg_hub_id)
    assert hub.node_count == 1
