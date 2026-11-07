"""`NodePlacementService` 를 실 저장소 셋에 물려 재는 실 DB 통합 테스트.

`RegistryGateService`(실제 `PostgresDeviceRepository`)와 `PostgresNodeRepository` 를
가짜 없이 그대로 조립한다 — 가짜 저장소(`FakeNodeRepository`)는 매장 경계·FK 를
파이썬으로 흉내만 내서, 락 술어·FK 위반이 실제로 어떻게 갈리는지는 실 DB 로만 잰다.

재는 것 셋: 다른 매장 409 · 매장 없는 허브에서 이동 · 해제 뒤 재배치.

로컬 Postgres 가 없으면 skip. 가드 계약은 `tests/integration/conftest.py` 한 곳에 있다.
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.common.error import AppException, DeviceErrorCode
from app.core.adapters.outbound.persistence.repositories.postgres_device_repository import (
    PostgresDeviceRepository,
)
from app.core.adapters.outbound.persistence.repositories.postgres_node_repository import (
    PostgresNodeRepository,
)
from app.core.domain.services.device.hub_whitelist_service import HubWhitelistService
from app.core.domain.services.device.node_placement_service import NodePlacementService
from app.core.domain.services.device.registry_gate_service import RegistryGateService

from tests.integration.conftest import DB_URL, make_integration_engine, purge_devices, seed_devices

STORE_ID = UUID("019701ce-0000-7000-8000-0000001d0001")
OTHER_STORE_ID = UUID("019701ce-0000-7000-8000-0000001d0002")
HUB_ID = UUID("019701ce-0000-7000-8000-0000001d0003")
FOREIGN_HUB_ID = UUID("019701ce-0000-7000-8000-0000001d0004")
UNASSIGNED_HUB_ID = UUID("019701ce-0000-7000-8000-0000001d0005")
HUB_MAC = "AA:11:00:00:04:01"
FOREIGN_HUB_MAC = "AA:11:00:00:04:02"
UNASSIGNED_HUB_MAC = "AA:11:00:00:04:03"
_MAC_PREFIX = "AA:11:00:00:05:"


def _node_mac(i: int) -> str:
    return f"{_MAC_PREFIX}{i:02X}"


@pytest.fixture()
def engine():
    engine = make_integration_engine(DB_URL)
    _cleanup(engine)
    _seed(engine)
    yield engine
    _cleanup(engine)
    engine.dispose()


def _seed(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into stores (id, name, address, region, store_type, status)
                values (:id, '노드 배치 서비스 매장', '주소', '지역', 'CAFE', 'ACTIVE')
                """
            ),
            {"id": str(STORE_ID)},
        )
        conn.execute(
            text(
                """
                insert into stores (id, name, address, region, store_type, status)
                values (:id, '노드 배치 서비스 다른 매장', '주소', '지역', 'CAFE', 'ACTIVE')
                """
            ),
            {"id": str(OTHER_STORE_ID)},
        )
        seed_devices(conn, (HUB_MAC, "HUB"), (FOREIGN_HUB_MAC, "HUB"), (UNASSIGNED_HUB_MAC, "HUB"))
        for hub_id, mac, name, store_id in (
            (HUB_ID, HUB_MAC, "허브", STORE_ID),
            (FOREIGN_HUB_ID, FOREIGN_HUB_MAC, "다른 매장 허브", OTHER_STORE_ID),
            (UNASSIGNED_HUB_ID, UNASSIGNED_HUB_MAC, "무소속 허브", None),
        ):
            conn.execute(
                text(
                    """
                    insert into hubs (id, store_id, name, mac_address, firmware_version, status)
                    values (:id, :store_id, :name, :mac, '1.0.0', 'ONLINE')
                    """
                ),
                {
                    "id": str(hub_id),
                    "store_id": str(store_id) if store_id else None,
                    "name": name,
                    "mac": mac,
                },
            )


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        for hub_id in (HUB_ID, FOREIGN_HUB_ID, UNASSIGNED_HUB_ID):
            conn.execute(text("delete from nodes where hub_id = :id"), {"id": str(hub_id)})
        conn.execute(text("delete from nodes where mac_address like :prefix"), {"prefix": f"{_MAC_PREFIX}%"})
        for hub_id in (HUB_ID, FOREIGN_HUB_ID, UNASSIGNED_HUB_ID):
            conn.execute(text("delete from hubs where id = :id"), {"id": str(hub_id)})
        conn.execute(
            text("delete from devices where mac_address like :prefix"), {"prefix": f"{_MAC_PREFIX}%"}
        )
        purge_devices(conn, HUB_MAC, FOREIGN_HUB_MAC, UNASSIGNED_HUB_MAC)
        conn.execute(
            text("delete from stores where id in (:a, :b)"), {"a": str(STORE_ID), "b": str(OTHER_STORE_ID)}
        )


def _service(engine) -> NodePlacementService:
    session_factory = sessionmaker(engine)
    node_repo = PostgresNodeRepository(session_factory)
    device_repo = PostgresDeviceRepository(session_factory)
    return NodePlacementService(
        node_repo,
        RegistryGateService(device_repo),
        HubWhitelistService(None, None, command_number_service=None, command_dispatch_service=None),
    )


def _register_node_device(engine, mac: str) -> None:
    with engine.begin() as conn:
        seed_devices(conn, (mac, "SENSOR_NODE"))


def _insert_node_directly(engine, *, hub_id: UUID, mac: str) -> UUID:
    """`attach` 를 거치지 않고 배치 줄을 바로 심는다 — 실제 서비스로는 못 만드는 상태
    (매장에서 뗀 허브에 이미 배치돼 있는 노드)를 재현하려는 것이다.
    """
    node_id = uuid4()
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into nodes (id, hub_id, mac_address, node_type, firmware_version, status)
                values (:id, :hub_id, :mac, 'SENSOR_NODE', '1.0.0', 'ONLINE')
                """
            ),
            {"id": str(node_id), "hub_id": str(hub_id), "mac": mac},
        )
    return node_id


class TestCrossStorePlacementIsRejected:
    def test_placing_a_node_owned_by_another_stores_hub_is_409(self, engine):
        """노드가 이미 다른 매장 허브에 있으면 이 매장에서 옮길 수 없다."""
        mac = _node_mac(1)
        _register_node_device(engine, mac)
        service = _service(engine)
        now = datetime.now(timezone.utc)
        # FOREIGN_HUB_ID(다른 매장)에 먼저 배치한다.
        service.attach(store_id=OTHER_STORE_ID, hub_id=FOREIGN_HUB_ID, mac_address=mac, limit=12, now=now)

        with pytest.raises(AppException) as exc:
            service.attach(store_id=STORE_ID, hub_id=HUB_ID, mac_address=mac, limit=12, now=now)

        assert exc.value.error_code is DeviceErrorCode.NODE_PLACED_ON_OTHER_HUB


class TestMovingFromAnUnassignedHubIsAllowed:
    def test_moving_from_a_hub_with_no_store_succeeds(self, engine):
        """매장에서 뗀 허브(store_id IS NULL)에 이미 배치돼 있던 노드도 다른 매장
        허브로 옮길 수 있다 — 무소속 허브의 노드가 명령을 영영 못 받는 채로 갇히지
        않는다.
        """
        mac = _node_mac(2)
        _register_node_device(engine, mac)
        original_node_id = _insert_node_directly(engine, hub_id=UNASSIGNED_HUB_ID, mac=mac)
        service = _service(engine)
        now = datetime.now(timezone.utc)

        outcome = service.attach(store_id=STORE_ID, hub_id=HUB_ID, mac_address=mac, limit=12, now=now)

        assert outcome.node.id == original_node_id
        assert outcome.node.hub_id == HUB_ID
        assert outcome.moved_from_hub_id == UNASSIGNED_HUB_ID


class TestReplacingAfterDetachSucceeds:
    def test_a_detached_node_can_be_placed_again(self, engine):
        """뗀 노드(hub_id NULL)를 다시 배치하면 새 배치로 성공한다 — 이동으로 안 잡힌다."""
        mac = _node_mac(3)
        _register_node_device(engine, mac)
        service = _service(engine)
        now = datetime.now(timezone.utc)
        placed = service.attach(store_id=STORE_ID, hub_id=HUB_ID, mac_address=mac, limit=12, now=now)
        node_id = placed.node.id

        service.unplace(store_id=STORE_ID, hub_id=HUB_ID, node_id=node_id, now=now)

        outcome = service.attach(store_id=STORE_ID, hub_id=HUB_ID, mac_address=mac, limit=12, now=now)

        assert outcome.node.id == node_id
        assert outcome.node.hub_id == HUB_ID
        # 뗀 상태(hub_id=None)에서 다시 배치한 것이라 "옮김"이 아니다.
        assert outcome.moved_from_hub_id is None
