"""`NodePlacementService.attach` — 입력 MAC 대소문자가 실 DB 에서 실제로 안전한가.

`PlaceNodeOnHubRequest.mac_address` 는 검증 없는 `str` 이다 — `NodePlacementService.attach`
가 게이트가 돌려준 정규형을 안 쓰고 **입력 문자열을 그대로** `NodeRepository.attach` 로
내려보내면, 대장(`devices`)은 canonical 대문자로 저장되므로 소문자 MAC 이 올 때:

  1. `devices`/`nodes` 조회(`WHERE mac_address = :mac`)가 전부 빈손이 되고,
  2. "다른 허브 소속" 판정이 조용히 건너뛰어지고,
  3. `Node.place(mac_address=소문자)` 의 INSERT 가 `fk_nodes_mac_address_devices`
     (대장이 대문자로 저장돼 있다)에 걸려 **번역 없는 IntegrityError(500)** 로 샜다.

가짜 저장소(`FakeNodeRepository`)는 FK 가 없어서 이 사고를 못 잡는다 — 그래서 이 판정은
반드시 실 Postgres 로 잰다. 서비스 계층(`NodePlacementService`)을 통째로 실 저장소
(`PostgresNodeRepository`·`PostgresDeviceRepository`)에 물려 재현한다.

로컬 Postgres 가 없으면 skip. 가드 계약은 `tests/integration/conftest.py` 한 곳에 있다.
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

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

STORE_ID = UUID("019701ce-0000-7000-8000-0000001c0001")
HUB_ID = UUID("019701ce-0000-7000-8000-0000001c0002")
HUB_MAC = "AA:11:00:00:03:00"
_MAC_PREFIX = "AA:11:00:00:03:"


def _node_mac(i: int) -> str:
    """canonical **대문자** — 대장·seed 가 저장하는 형식."""
    return f"{_MAC_PREFIX}{i:02x}".upper()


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
                values (:id, 'MAC 정규화 확인 매장', '주소', '지역', 'CAFE', 'ACTIVE')
                """
            ),
            {"id": str(STORE_ID)},
        )
        seed_devices(conn, (HUB_MAC, "HUB"))
        conn.execute(
            text(
                """
                insert into hubs (id, store_id, name, mac_address, firmware_version, status)
                values (:id, :store_id, '허브', :mac, '1.0.0', 'ONLINE')
                """
            ),
            {"id": str(HUB_ID), "store_id": str(STORE_ID), "mac": HUB_MAC},
        )


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("delete from nodes where hub_id = :id"), {"id": str(HUB_ID)})
        conn.execute(text("delete from hubs where id = :id"), {"id": str(HUB_ID)})
        conn.execute(
            text("delete from devices where mac_address like :prefix"), {"prefix": f"{_MAC_PREFIX}%"}
        )
        purge_devices(conn, HUB_MAC)
        conn.execute(text("delete from stores where id = :id"), {"id": str(STORE_ID)})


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


def _stored_mac(engine, node_id) -> str:
    with engine.connect() as conn:
        return conn.execute(
            text("select mac_address from nodes where id = :id"), {"id": str(node_id)}
        ).scalar_one()


class TestAttachAcceptsAnyInputCase:
    """대장은 canonical 대문자로만 등록되지만, 배치 요청 MAC 은 대소문자가 섞여 올 수 있다."""

    def test_a_lowercase_mac_is_placed_not_500(self, engine):
        """소문자 MAC 배치가 IntegrityError(500) 대신 정상 처리되는지 확인한다."""
        canonical_mac = _node_mac(1)
        _register_node_device(engine, canonical_mac)
        service = _service(engine)

        outcome = service.attach(
            store_id=STORE_ID,
            hub_id=HUB_ID,
            mac_address=canonical_mac.lower(),
            limit=12,
            now=datetime.now(timezone.utc),
        )
        node = outcome.node

        assert node.hub_id == HUB_ID
        # 저장값은 입력 그대로(소문자)가 아니라 대장의 canonical 표기(대문자)다.
        assert _stored_mac(engine, node.id) == canonical_mac
        assert node.mac_address == canonical_mac

    def test_a_mixed_case_mac_is_placed(self, engine):
        canonical_mac = _node_mac(2)
        _register_node_device(engine, canonical_mac)
        service = _service(engine)
        mixed = "".join(c.lower() if i % 2 else c for i, c in enumerate(canonical_mac))

        outcome = service.attach(
            store_id=STORE_ID, hub_id=HUB_ID, mac_address=mixed, limit=12, now=datetime.now(timezone.utc)
        )
        node = outcome.node

        assert _stored_mac(engine, node.id) == canonical_mac

    def test_reattaching_with_a_different_case_is_still_idempotent(self, engine):
        """같은 물건을 대문자로 한 번, 소문자로 한 번 배치해도 행이 하나여야 한다."""
        canonical_mac = _node_mac(3)
        _register_node_device(engine, canonical_mac)
        service = _service(engine)

        first = service.attach(
            store_id=STORE_ID,
            hub_id=HUB_ID,
            mac_address=canonical_mac,
            limit=12,
            now=datetime.now(timezone.utc),
        )
        second = service.attach(
            store_id=STORE_ID,
            hub_id=HUB_ID,
            mac_address=canonical_mac.lower(),
            limit=12,
            now=datetime.now(timezone.utc),
        )

        assert second.node.id == first.node.id
        with engine.connect() as conn:
            count = conn.execute(
                text("select count(*) from nodes where mac_address = :mac"), {"mac": canonical_mac}
            ).scalar_one()
        assert count == 1

    def test_a_malformed_mac_is_device_not_registered_not_a_crash(self, engine):
        service = _service(engine)

        with pytest.raises(AppException) as exc:
            service.attach(
                store_id=STORE_ID,
                hub_id=HUB_ID,
                mac_address="not-a-mac",
                limit=12,
                now=datetime.now(timezone.utc),
            )

        assert exc.value.error_code is DeviceErrorCode.DEVICE_NOT_REGISTERED
