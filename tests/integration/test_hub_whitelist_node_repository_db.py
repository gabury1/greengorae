"""`NodeRepository` 화이트리스트 원자 셋 + `announce` 계약 변경 — 실 DB 통합 테스트.

허브 화이트리스트 원자들의 실 SQL 그물이다. 재는 것 넷.

- `list_member_macs`: 그 허브 밑 멤버 전체를 **판정 없이**(폐기 포함) 돌려준다. "다른 허브
  노드 안 섞임"은 여기서 실 DB 로 잰다 — 가짜 저장소를 쓰는 단위 테스트는 이 사실을 못 잰다.
- `attach`: 신규 배치 · 같은 허브 재배치(멱등, 안 씀) · 다른 허브 거부 · 허브 부재 ·
  같은 매장 안 이동 · 동시 배치 경합(같은 MAC 두 허브·같은 허브 용량 한도) ·
  `announce` 와의 경합.
- `detach`: 행은 지우지 않고 `hub_id`·`aircon_id` 를 비운다. 미보고 행·보고 이력이
  있는 행 둘 다 같은 방식으로 떼어지고 이력이 남는지를 잰다.
- `announce`: 다른 허브가 이미 주인인 MAC 의 재보고는 소속을 안 바꾸고 `None`.

로컬 Postgres 가 없으면 skip. 가드 계약은 `tests/integration/conftest.py` 한 곳에 있다.
"""

from __future__ import annotations

import threading
import time
from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import sessionmaker

from app.common.error import AppException, DeviceErrorCode
from app.core.adapters.outbound.persistence.queries.postgres_device_queries import PostgresDeviceQueries
from app.core.adapters.outbound.persistence.repositories.postgres_node_repository import (
    PostgresNodeRepository,
)
from app.core.domain.models.device.node import Node
from app.core.ports.contracts.hub_whitelist import NodeAttachFacts

from tests.integration.conftest import DB_URL, make_integration_engine, purge_devices, seed_devices

# 이 파일 전용 id/mac 블록 — 형제 통합 파일과 안 겹치게 좁은 접두사를 쓴다.
STORE_ID = UUID("019701ce-0000-7000-8000-0000001a0001")
HUB_A_ID = UUID("019701ce-0000-7000-8000-0000001a0002")
HUB_B_ID = UUID("019701ce-0000-7000-8000-0000001a0003")
HUB_A_MAC = "AA:11:00:00:00:01"
HUB_B_MAC = "AA:11:00:00:00:02"
_MAC_PREFIX = "AA:11:00:00:01:"
# 배치는 같은 매장 안에서는 노드를 옮기고 다른 매장이면 거부한다 — 그 갈래를 재현하려면
# 세 번째 허브가 필요하다. HUB_A/HUB_B 는 이미 같은 매장(STORE_ID)이라 "같은 매장 이동"은
# 그 둘로 재현하고, "다른 매장 거부"는 별도 매장의 HUB_C 로 재현한다.
OTHER_STORE_ID = UUID("019701ce-0000-7000-8000-0000001a0004")
HUB_C_ID = UUID("019701ce-0000-7000-8000-0000001a0005")
HUB_C_MAC = "AA:11:00:00:00:03"
# 매장에서 뗀 허브(`store_id IS NULL`)도 재현하려면 네 번째 허브가 필요하다
# (A/B/C 는 전부 매장이 있다).
HUB_D_ID = UUID("019701ce-0000-7000-8000-0000001a0006")
HUB_D_MAC = "AA:11:00:00:00:04"


def _node_mac(i: int) -> str:
    # `:02X`(대문자) — canonical MAC 은 전부 대문자다(`MacAddress` 값객체). 저장값이 이미
    # canonical 이라는 불변식에 기대므로, 이 헬퍼도 비canonical 값을 만들면 안 된다.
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
                values (:id, '화이트리스트 노드저장소 매장', '주소', '지역', 'CAFE', 'ACTIVE')
                """
            ),
            {"id": str(STORE_ID)},
        )
        conn.execute(
            text(
                """
                insert into stores (id, name, address, region, store_type, status)
                values (:id, '화이트리스트 노드저장소 다른 매장', '주소', '지역', 'CAFE', 'ACTIVE')
                """
            ),
            {"id": str(OTHER_STORE_ID)},
        )
        seed_devices(conn, (HUB_A_MAC, "HUB"), (HUB_B_MAC, "HUB"), (HUB_C_MAC, "HUB"), (HUB_D_MAC, "HUB"))
        for hub_id, mac, name, store_id in (
            (HUB_A_ID, HUB_A_MAC, "허브 A", STORE_ID),
            (HUB_B_ID, HUB_B_MAC, "허브 B", STORE_ID),
            (HUB_C_ID, HUB_C_MAC, "허브 C(다른 매장)", OTHER_STORE_ID),
            (HUB_D_ID, HUB_D_MAC, "허브 D(무소속)", None),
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
                    "store_id": str(store_id) if store_id is not None else None,
                    "name": name,
                    "mac": mac,
                },
            )


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        # work_order_devices.node_id/hub_id 는 ON DELETE SET NULL 이라 nodes/hubs 를 먼저
        # 지워도 안 막히지만, work_orders.store_id 는 기본(NO ACTION)이라 이 매장의
        # 작업서 자체를 먼저 지워야 아래 `delete from stores` 가 안 막힌다.
        conn.execute(
            text(
                """
                delete from work_order_devices
                where work_order_id in (
                    select id from work_orders where store_id in (:store_id, :other_store_id)
                )
                """
            ),
            {"store_id": str(STORE_ID), "other_store_id": str(OTHER_STORE_ID)},
        )
        conn.execute(
            text("delete from work_orders where store_id in (:store_id, :other_store_id)"),
            {"store_id": str(STORE_ID), "other_store_id": str(OTHER_STORE_ID)},
        )
        # mac_address 접두사로 찾는다(hub_id 로 찾으면 안 된다) — detach 뒤엔
        # hub_id 가 NULL 이라 그 술어로는 안 걸린다.
        conn.execute(
            text(
                "delete from sensor_readings where node_id in "
                "(select id from nodes where mac_address like :prefix)"
            ),
            {"prefix": f"{_MAC_PREFIX}%"},
        )
        conn.execute(
            text(
                "delete from device_commands where node_id in "
                "(select id from nodes where mac_address like :prefix)"
            ),
            {"prefix": f"{_MAC_PREFIX}%"},
        )
        conn.execute(
            text("delete from nodes where mac_address like :prefix or hub_id in (:a, :b, :c, :d)"),
            {
                "prefix": f"{_MAC_PREFIX}%",
                "a": str(HUB_A_ID),
                "b": str(HUB_B_ID),
                "c": str(HUB_C_ID),
                "d": str(HUB_D_ID),
            },
        )
        conn.execute(
            text("delete from hubs where id in (:a, :b, :c, :d)"),
            {"a": str(HUB_A_ID), "b": str(HUB_B_ID), "c": str(HUB_C_ID), "d": str(HUB_D_ID)},
        )
        conn.execute(
            text("delete from aircons where store_id in (:store_id, :other_store_id)"),
            {"store_id": str(STORE_ID), "other_store_id": str(OTHER_STORE_ID)},
        )
        conn.execute(
            text("delete from devices where mac_address like :prefix"), {"prefix": f"{_MAC_PREFIX}%"}
        )
        purge_devices(conn, HUB_A_MAC, HUB_B_MAC, HUB_C_MAC, HUB_D_MAC)
        conn.execute(
            text("delete from stores where id in (:store_id, :other_store_id)"),
            {"store_id": str(STORE_ID), "other_store_id": str(OTHER_STORE_ID)},
        )


def _register_node_device(engine, mac: str, *, retired: bool = False) -> None:
    with engine.begin() as conn:
        seed_devices(conn, (mac, "SENSOR_NODE"))
        if retired:
            conn.execute(text("update devices set retired_at = now() where mac_address = :mac"), {"mac": mac})


def _repo(engine) -> PostgresNodeRepository:
    return PostgresNodeRepository(sessionmaker(engine))


def _insert_node(engine, *, hub_id: UUID, mac: str, last_seen_at=None, aircon_id: UUID | None = None) -> UUID:
    node_id = uuid4()
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into nodes
                    (id, hub_id, aircon_id, mac_address, node_type, firmware_version, status, last_seen_at)
                values (:id, :hub_id, :aircon_id, :mac, 'SENSOR_NODE', '1.0.0', 'ONLINE', :last_seen_at)
                """
            ),
            {
                "id": str(node_id),
                "hub_id": str(hub_id),
                "aircon_id": str(aircon_id) if aircon_id is not None else None,
                "mac": mac,
                "last_seen_at": last_seen_at,
            },
        )
    return node_id


def _insert_aircon(engine, *, store_id: UUID) -> UUID:
    aircon_id = uuid4()
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into aircons (id, store_id, name, brand, protocol, rated_kw, status)
                values (:id, :store_id, '에어컨', 'SAMSUNG', 'IR', 2.5, 'ACTIVE')
                """
            ),
            {"id": str(aircon_id), "store_id": str(store_id)},
        )
    return aircon_id


def _decide_detach(node: Node) -> Node:
    return node.unplace(now=datetime.now(timezone.utc))


def _place_or_return_existing(facts: NodeAttachFacts, *, hub_id: UUID, mac: str) -> Node:
    """가장 단순한 decide — 없으면 배치, 있으면(같은 허브라고 **가정**) 그대로 반환.

    호출부가 이미 "같은 허브 재배치만" 시나리오로 쓸 때 전용이다 — 다른 허브 소유를
    거부하는 판정은 `_decide_place_or_reject_other_hub` 가 진다. 하나로 합치지 않는
    이유는 경합 테스트(교차 허브 배치)가 그 거부 판정 자체를 재는 자리라서다.
    """
    if facts.existing is not None:
        return facts.existing
    return Node.place(hub_id=hub_id, mac_address=mac, node_type="SENSOR_NODE", now=datetime.now(timezone.utc))


def _decide_place_or_reject_other_hub(facts: NodeAttachFacts, *, hub_id: UUID, mac: str) -> Node:
    """`NodePlacementService.attach` 의 실제 판정을 흉내낸다 — 다른 허브 소유는 거부."""
    if facts.existing is not None:
        if facts.existing.hub_id != hub_id:
            raise AppException(DeviceErrorCode.NODE_PLACED_ON_OTHER_HUB)
        return facts.existing
    return Node.place(hub_id=hub_id, mac_address=mac, node_type="SENSOR_NODE", now=datetime.now(timezone.utc))


class TestListMemberMacs:
    def test_only_this_hubs_members_come_back(self, engine):
        """다른 허브 노드가 안 섞이는지 여기서 실 DB 로 잰다."""
        mac_a, mac_b = _node_mac(1), _node_mac(2)
        _register_node_device(engine, mac_a)
        _register_node_device(engine, mac_b)
        _insert_node(engine, hub_id=HUB_A_ID, mac=mac_a)
        _insert_node(engine, hub_id=HUB_B_ID, mac=mac_b)
        repo = _repo(engine)

        members_a = repo.list_member_macs(HUB_A_ID)

        assert [m.mac_address for m in members_a] == [mac_a.upper()]

    def test_retired_devices_are_included_but_marked(self, engine):
        """폐기 제외는 이 슬롯이 안 한다 — `retired` 플래그만 채운다."""
        alive_mac, retired_mac = _node_mac(3), _node_mac(4)
        _register_node_device(engine, alive_mac)
        _register_node_device(engine, retired_mac, retired=True)
        _insert_node(engine, hub_id=HUB_A_ID, mac=alive_mac)
        _insert_node(engine, hub_id=HUB_A_ID, mac=retired_mac)
        repo = _repo(engine)

        members = {m.mac_address: m.retired for m in repo.list_member_macs(HUB_A_ID)}

        assert members == {alive_mac.upper(): False, retired_mac.upper(): True}

    def test_a_hub_with_no_members_returns_empty(self, engine):
        assert _repo(engine).list_member_macs(HUB_A_ID) == ()


class TestAttachPlacesANewNode:
    def test_a_brand_new_mac_is_inserted(self, engine):
        mac = _node_mac(10)
        _register_node_device(engine, mac)
        repo = _repo(engine)

        node = repo.attach(
            store_id=STORE_ID,
            hub_id=HUB_A_ID,
            mac_address=mac,
            decide=lambda facts: _place_or_return_existing(facts, hub_id=HUB_A_ID, mac=mac),
        )

        assert node.hub_id == HUB_A_ID
        stored = [m.mac_address for m in repo.list_member_macs(HUB_A_ID)]
        assert mac.upper() in stored

    def test_reattaching_to_the_same_hub_does_not_write_a_new_row(self, engine):
        mac = _node_mac(11)
        _register_node_device(engine, mac)
        repo = _repo(engine)
        first = repo.attach(
            store_id=STORE_ID,
            hub_id=HUB_A_ID,
            mac_address=mac,
            decide=lambda facts: _place_or_return_existing(facts, hub_id=HUB_A_ID, mac=mac),
        )

        second = repo.attach(
            store_id=STORE_ID,
            hub_id=HUB_A_ID,
            mac_address=mac,
            decide=lambda facts: _place_or_return_existing(facts, hub_id=HUB_A_ID, mac=mac),
        )

        assert second.id == first.id
        assert len(repo.list_member_macs(HUB_A_ID)) == 1

    def test_missing_hub_raises_hub_not_found(self, engine):
        mac = _node_mac(12)
        _register_node_device(engine, mac)
        repo = _repo(engine)

        with pytest.raises(AppException) as exc:
            repo.attach(
                store_id=STORE_ID,
                hub_id=uuid4(),
                mac_address=mac,
                decide=lambda facts: _place_or_return_existing(facts, hub_id=HUB_A_ID, mac=mac),
            )

        assert exc.value.error_code is DeviceErrorCode.HUB_NOT_FOUND

    def test_the_decide_callback_sees_the_existing_row_from_another_hub(self, engine):
        """`decide` 가 다른 허브 소유를 보고 거부하면 아무것도 안 바뀐다."""
        mac = _node_mac(13)
        _register_node_device(engine, mac)
        node_id = _insert_node(engine, hub_id=HUB_A_ID, mac=mac)
        repo = _repo(engine)

        def _reject_other_hub(facts: NodeAttachFacts) -> Node:
            assert facts.existing is not None
            assert facts.existing.hub_id == HUB_A_ID
            raise AppException(DeviceErrorCode.NODE_PLACED_ON_OTHER_HUB)

        with pytest.raises(AppException) as exc:
            repo.attach(store_id=STORE_ID, hub_id=HUB_B_ID, mac_address=mac, decide=_reject_other_hub)

        assert exc.value.error_code is DeviceErrorCode.NODE_PLACED_ON_OTHER_HUB
        with engine.connect() as conn:
            row = (
                conn.execute(text("select hub_id from nodes where id = :id"), {"id": str(node_id)})
                .mappings()
                .one()
            )
        assert row["hub_id"] == HUB_A_ID

    def test_the_decide_callback_gets_the_other_hubs_and_stores_names(self, engine):
        """원자가 다른 허브·매장 이름을 실 조인으로 읽어 `decide` 에 넘기는지 잰다.

        `decide` 가 이 이름으로 사람이 읽을 409 detail 을 짓는다
        (`node_placement_service._cross_store_conflict_detail`) — 이 테스트는 그
        재료(`NodeAttachFacts.existing_hub_name`·`existing_store_name`)가 실 DB 조인
        결과와 맞는지만 잰다.
        """
        mac = _node_mac(14)
        _register_node_device(engine, mac)
        _insert_node(engine, hub_id=HUB_A_ID, mac=mac)
        repo = _repo(engine)

        def _capture_and_reject(facts: NodeAttachFacts) -> Node:
            assert facts.existing_hub_name == "허브 A"
            assert facts.existing_store_name == "화이트리스트 노드저장소 매장"
            raise AppException(DeviceErrorCode.NODE_PLACED_ON_OTHER_HUB)

        with pytest.raises(AppException) as exc:
            repo.attach(store_id=OTHER_STORE_ID, hub_id=HUB_C_ID, mac_address=mac, decide=_capture_and_reject)

        assert exc.value.error_code is DeviceErrorCode.NODE_PLACED_ON_OTHER_HUB


class TestAttachConcurrency:
    """동시 배치 경합 — 실 스레드 두 개로 실제 DB 락 순서를 잰다."""

    def test_two_concurrent_attaches_hit_the_capacity_limit_serially(self, engine):
        """허브 락이 두 트랜잭션을 직렬화한다 — 하나는 통과, 하나는 한도 초과로 거절된다.

        capacity=1 로 세팅한 decide 를 써서, 허브 락(`hubs FOR UPDATE`) 순서 덕에 두 번째
        트랜잭션이 첫 번째가 커밋한 뒤의 멤버 목록(1명)을 보고 거절하는지를 잰다.
        """
        mac_1, mac_2 = _node_mac(20), _node_mac(21)
        _register_node_device(engine, mac_1)
        _register_node_device(engine, mac_2)
        start = threading.Barrier(2)
        results: dict[str, object] = {}

        def _decide_with_limit_one(facts: NodeAttachFacts, *, mac: str) -> Node:
            if len(facts.members) >= 1:
                raise AppException(DeviceErrorCode.HUB_NODE_LIMIT_EXCEEDED)
            return Node.place(
                hub_id=HUB_A_ID, mac_address=mac, node_type="SENSOR_NODE", now=datetime.now(timezone.utc)
            )

        def _attempt(key: str, mac: str):
            repo = _repo(engine)
            start.wait(timeout=10)
            try:
                node = repo.attach(
                    store_id=STORE_ID,
                    hub_id=HUB_A_ID,
                    mac_address=mac,
                    decide=lambda f: _decide_with_limit_one(f, mac=mac),
                )
                results[key] = ("ok", node.id)
            except AppException as exc:
                results[key] = ("error", exc.error_code)

        threads = [
            threading.Thread(target=_attempt, args=("t1", mac_1)),
            threading.Thread(target=_attempt, args=("t2", mac_2)),
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)

        outcomes = [results["t1"][0], results["t2"][0]]
        assert outcomes.count("ok") == 1, f"정확히 하나만 성공해야 한다: {results}"
        assert outcomes.count("error") == 1, f"정확히 하나만 거절돼야 한다: {results}"
        errored = results["t1"] if results["t1"][0] == "error" else results["t2"]
        assert errored[1] is DeviceErrorCode.HUB_NODE_LIMIT_EXCEEDED
        assert len(_repo(engine).list_member_macs(HUB_A_ID)) == 1

    def test_the_same_mac_attached_to_two_hubs_at_once_only_one_wins(self, engine):
        """`ON CONFLICT DO NOTHING` 이 진 쪽을 `NODE_PLACEMENT_CONFLICT` 로 번역한다.

        둘 다 `existing=None` 을 보고(락이 없는 키라 서로 못 본다, 포트 실측) 새 행을
        만들려 하므로 `uq_nodes_mac_address` 경합이 실제로 발생한다. `decide` 는 실제
        `NodePlacementService` 처럼 "다른 허브 소유"를 거부한다 — 그래야 진 쪽이 나중에
        다시 읽었을 때 이긴 쪽의 행을 보고 조용히 "그대로 반환"해 버리는 거짓 성공을
        피한다(처음에 이 헬퍼 없이 짰다가 정확히 이 거짓 성공이 실측됐다).
        """
        mac = _node_mac(22)
        _register_node_device(engine, mac)
        start = threading.Barrier(2)
        results: dict[str, object] = {}

        def _attempt(key: str, hub_id: UUID):
            repo = _repo(engine)
            start.wait(timeout=10)
            try:
                node = repo.attach(
                    store_id=STORE_ID,
                    hub_id=hub_id,
                    mac_address=mac,
                    decide=lambda facts: _decide_place_or_reject_other_hub(facts, hub_id=hub_id, mac=mac),
                )
                results[key] = ("ok", node.hub_id)
            except AppException as exc:
                results[key] = ("error", exc.error_code)

        threads = [
            threading.Thread(target=_attempt, args=("t1", HUB_A_ID)),
            threading.Thread(target=_attempt, args=("t2", HUB_B_ID)),
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)

        outcomes = [results["t1"][0], results["t2"][0]]
        assert outcomes.count("ok") == 1, f"정확히 하나만 성공해야 한다: {results}"
        assert outcomes.count("error") == 1, f"정확히 하나만 경합으로 져야 한다: {results}"
        errored = results["t1"] if results["t1"][0] == "error" else results["t2"]
        assert errored[1] in (
            DeviceErrorCode.NODE_PLACEMENT_CONFLICT,
            DeviceErrorCode.NODE_PLACED_ON_OTHER_HUB,
        )
        with engine.connect() as conn:
            count = conn.execute(
                text("select count(*) from nodes where mac_address = :mac"), {"mac": mac}
            ).scalar_one()
        assert count == 1, "경합 후에도 행은 정확히 하나여야 한다(중복 삽입 없음)"

    def test_attach_and_announce_racing_on_the_same_new_mac_never_500s(self, engine):
        """배치(사람)와 첫 보고(기기)가 같은 새 MAC 에 동시에 온다 — 어느 쪽이 이겨도 500 없음.

        승자는 시점에 따라 갈리지만, 패자가 받는 것은
        번역 없는 예외가 아니라 도메인 예외(`NODE_PLACEMENT_CONFLICT`)이거나 조용한
        성공(announce 의 upsert 특성상 같은 허브면 그대로 갱신도 성립)이어야 한다 —
        어느 쪽도 `IntegrityError` 가 새어나가면 안 된다.
        """
        mac = _node_mac(23)
        _register_node_device(engine, mac)
        start = threading.Barrier(2)
        results: dict[str, object] = {}

        def _attach():
            repo = _repo(engine)
            start.wait(timeout=10)
            try:
                node = repo.attach(
                    store_id=STORE_ID,
                    hub_id=HUB_A_ID,
                    mac_address=mac,
                    decide=lambda facts: _place_or_return_existing(facts, hub_id=HUB_A_ID, mac=mac),
                )
                results["attach"] = ("ok", node.hub_id)
            except AppException as exc:
                results["attach"] = ("error", exc.error_code)

        def _announce():
            repo = _repo(engine)
            start.wait(timeout=10)
            now = datetime.now(timezone.utc)
            result = repo.announce(
                Node.provision(hub_id=HUB_A_ID, mac_address=mac, node_type="SENSOR_NODE", now=now)
            )
            results["announce"] = ("ok", None) if result is not None else ("none", None)

        threads = [threading.Thread(target=_attach), threading.Thread(target=_announce)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)

        # 무엇보다 먼저 — 스레드 안에서 AppException 이외의 예외(500 이 됐을 것)가 없어야 한다.
        assert set(results.keys()) == {"attach", "announce"}
        assert results["attach"][0] in ("ok", "error")
        assert results["announce"][0] in ("ok", "none")
        with engine.connect() as conn:
            count = conn.execute(
                text("select count(*) from nodes where mac_address = :mac"), {"mac": mac}
            ).scalar_one()
        assert count == 1, "경합 후에도 행은 정확히 하나다"

    def test_attach_waits_for_the_devices_row_locked_by_a_concurrent_retire(self, engine):
        """`devices` 재잠금이 진짜인지 **시간**으로 잰다.

        `RegistryGateService` 는 `attach` 원자보다 먼저, 잠금 없는 별도 트랜잭션에서 폐기
        여부를 읽는다. 그 판정과 이 원자의 락 획득 사이에 다른 트랜잭션(폐기)이 끼면
        이미 폐기된 물건이 배치될 수 있는 창이 있었다 — 이 테스트는 `attach` 가 그
        `devices` 행을 **실제로** 재잠그는지(그래서 그 창이 닫히는지) 시간으로 증명한다.

        재는 방식(위 `test_announce_waits_for_the_hub_row_locked_by_unassign` 과 같은
        틀): 스레드 A 가 `devices` 행을 `FOR UPDATE` 로 잡고 그 트랜잭션 **안에서**
        `retired_at` 을 세팅한 채 `_HOLD` 만큼 커밋을 늦춘다(`RetireDeviceUsecase` 를
        직접 부르지 않고 흉내낸다 — 그 유즈케이스도 결국 같은 PK 를 `FOR UPDATE` 로
        잡고 `UPDATE` 하므로 락 행동이 같다). 스레드 B 는 A 가 락을 잡은 것을 확인한
        뒤 `attach` 를 부른다.
          막힌다   → B 의 소요가 `_HOLD` 에 가깝고, A 가 커밋한 뒤에야 값을 보므로
                     `decide` 가 받는 `device_retired` 가 `True` 다 → `DEVICE_RETIRED`.
          안 막힌다 → B 가 즉시 끝나고, A 의 커밋 전 값(미폐기)을 보고 배치를 승인한다
                     — 이 테스트가 잡으려는 그 경합이다.
        """
        _HOLD = 0.5
        mac = _node_mac(24)
        _register_node_device(engine, mac)
        held = threading.Event()
        failures: list[BaseException] = []
        elapsed: dict[str, float] = {}

        def _hold_the_devices_row_and_retire_inside_it():
            try:
                with engine.connect() as conn:
                    with conn.begin():
                        conn.execute(
                            text("select mac_address from devices where mac_address = :mac for update"),
                            {"mac": mac},
                        )
                        conn.execute(
                            text("update devices set retired_at = now() where mac_address = :mac"),
                            {"mac": mac},
                        )
                        held.set()
                        time.sleep(_HOLD)
            except BaseException as exc:  # noqa: BLE001 - 스레드에서 삼키면 초록으로 위장된다
                failures.append(exc)
                held.set()

        def _decide_reject_if_retired(facts: NodeAttachFacts) -> Node:
            if facts.device_retired:
                raise AppException(DeviceErrorCode.DEVICE_RETIRED)
            return Node.place(
                hub_id=HUB_A_ID, mac_address=mac, node_type="SENSOR_NODE", now=datetime.now(timezone.utc)
            )

        holder = threading.Thread(target=_hold_the_devices_row_and_retire_inside_it)
        holder.start()
        try:
            assert held.wait(timeout=10), "A 가 devices 행을 못 잡았다"
            repo = _repo(engine)
            started = time.monotonic()
            try:
                repo.attach(
                    store_id=STORE_ID, hub_id=HUB_A_ID, mac_address=mac, decide=_decide_reject_if_retired
                )
                outcome = ("ok", None)
            except AppException as exc:
                outcome = ("error", exc.error_code)
            elapsed["attach"] = time.monotonic() - started
        finally:
            holder.join(timeout=10)

        assert failures == [], f"락을 쥔 스레드가 터졌다: {failures}"
        assert elapsed["attach"] >= _HOLD * 0.6, (
            "attach 가 `FOR UPDATE` 로 잡힌 devices 행을 기다리지 않았다 — 그러면 게이트 "
            f"통과 뒤 동시 폐기를 재판정에서 놓친다(소요 {elapsed['attach']:.3f}s)"
        )
        assert outcome == ("error", DeviceErrorCode.DEVICE_RETIRED), (
            f"A 가 커밋한 폐기를 attach 가 재판정에서 못 봤다: {outcome}"
        )
        with engine.connect() as conn:
            count = conn.execute(
                text("select count(*) from nodes where mac_address = :mac"), {"mac": mac}
            ).scalar_one()
        assert count == 0, "거절됐으므로 노드 행이 생기면 안 된다"

    def test_a_stale_peek_is_detected_as_a_placement_conflict(self, engine):
        """낡은 엿봄 케이스 — "엿본 값이 낡았다" 갈래(`NODE_PLACEMENT_CONFLICT`)를 재현한다.

        엿봄(잠금 없음) 뒤 실제 락 사이의 창을 보조 스레드로 강제한다 —
        HUB_B(우리 attach 가 잠글 대상 중 하나)를 미리 잠가 우리 attach 를 "엿본
        뒤, 락 문장에서" 묶어 두고, 그 사이 다른 트랜잭션이 같은 MAC 을 HUB_D(우리가
        안 잠근 허브)로 실제로 옮겨 커밋한다. HUB_B 락을 풀어 우리 attach 를 마저
        진행시키면, 다시 읽은 `nodes` 행의 실제 `hub_id`(HUB_D)가 우리가 잠근 집합
        ({HUB_A, HUB_B})에 없어 `NODE_PLACEMENT_CONFLICT` 로 물러나야 한다.
        """
        mac = _node_mac(24)
        _register_node_device(engine, mac)
        _insert_node(engine, hub_id=HUB_A_ID, mac=mac, last_seen_at=None)
        holding_b = threading.Event()
        release_b = threading.Event()
        holder_failures: list[BaseException] = []

        def _hold_hub_b():
            try:
                with engine.connect() as conn:
                    with conn.begin():
                        conn.execute(
                            text("select id from hubs where id = :id for update"), {"id": str(HUB_B_ID)}
                        )
                        holding_b.set()
                        release_b.wait(timeout=10)
            except BaseException as exc:  # noqa: BLE001
                holder_failures.append(exc)
                holding_b.set()

        holder = threading.Thread(target=_hold_hub_b)
        holder.start()

        attach_done = threading.Event()
        attach_result: dict[str, object] = {}

        def _attach_a_to_b():
            try:
                repo = _repo(engine)
                node = repo.attach(
                    store_id=STORE_ID,
                    hub_id=HUB_B_ID,
                    mac_address=mac,
                    decide=lambda facts: _decide_move_if_same_store(
                        facts, hub_id=HUB_B_ID, mac=mac, now=datetime.now(timezone.utc)
                    ),
                )
                attach_result["node"] = node
            except AppException as exc:
                attach_result["error"] = exc
            finally:
                attach_done.set()

        try:
            assert holding_b.wait(timeout=10), "보조 스레드가 HUB_B 를 못 잠갔다"
            mover = threading.Thread(target=_attach_a_to_b)
            mover.start()
            time.sleep(0.3)
            assert not attach_done.is_set(), "attach 가 HUB_B 대기 없이 끝났다 — 보조 락이 안 걸렸다"

            # 그 사이 노드를 HUB_D(우리가 안 잠근 허브)로 실제로 옮겨 커밋한다 — 위
            # attach 의 (락 이전) 엿본 값을 낡게 만든다. `attach()` 를 다시 부르면 이
            # 호출도 HUB_A 를 잠가야 하는데 그 행은 이미 위 attach 가 (오름차순 락으로
            # HUB_B 보다 먼저) 쥐고 있어 서로 물린다 — 그래서 원자를 안 거치고 원시
            # SQL 로 직접 옮긴다("다른 트랜잭션이 이미 옮겨 놨다"는 사실만 필요하지,
            # 그 트랜잭션이 이 원자를 통했는지는 이 테스트의 관심사가 아니다).
            with engine.begin() as conn:
                conn.execute(
                    text("update nodes set hub_id = :hub_id, updated_at = now() where mac_address = :mac"),
                    {"hub_id": str(HUB_D_ID), "mac": mac},
                )
        finally:
            release_b.set()
            holder.join(timeout=10)
            attach_done.wait(timeout=10)
            mover.join(timeout=10)

        assert holder_failures == [], f"보조 락 스레드가 터졌다: {holder_failures}"
        assert "error" in attach_result, f"낡은 엿봄이 조용히 성공해 버렸다: {attach_result}"
        assert attach_result["error"].error_code is DeviceErrorCode.NODE_PLACEMENT_CONFLICT
        with engine.connect() as conn:
            row = conn.execute(text("select hub_id from nodes where mac_address = :mac"), {"mac": mac}).one()
        assert row.hub_id == HUB_D_ID, "물러난 attach 가 실제 소속을 흔들면 안 된다"


class TestAttachHubLockDoesNotDeadlockWithAnnounce:
    """`attach` 가 실제로 쥐는 허브 락이 `announce` 의 FK 락과 AB-BA 로 안 물리는가.

    조사 배경 — `attach` 가 대상 허브를 `FOR UPDATE` 로 걸던 옛 코드에서는, 같은 새
    MAC 으로 `announce` 의 INSERT 가 동시에 오면 실제로 결정적 AB-BA 교착이 났다:
    `announce` 의 INSERT 는 FK(`nodes.hub_id → hubs.id`) 때문에 그 허브 행을
    `FOR KEY SHARE` 로 걸려다 `attach` 의 `FOR UPDATE` 에 막혔고(①), 그 INSERT 는
    막히기 전에 이미 `mac_address` 유니크 인덱스에 커밋 전 항목을 심어 둔 채였다 —
    인덱스 삽입은 힙 삽입 직후에 일어나고 FK 검사(AFTER ROW 트리거)는 그보다 뒤에 도는
    같은 문장 내부 단계라서다. 그 상태에서 `attach` 가 같은 MAC 으로 자기 몫 INSERT 를
    시도하면 그 커밋 전 항목 때문에 `announce` 의 트랜잭션 종료를 기다리게 됐다(②).
    ①과 ②가 서로를 기다리는 순환이라 Postgres 의 교착 탐지기가 한쪽을 죽였다.

    지금은 `attach` 가 허브를 `FOR NO KEY UPDATE` 로 건다(포트 어댑터의 해당 NOTE 참조) —
    `FOR KEY SHARE` 와 충돌하지 않으므로 ①이 아예 안 생긴다.

    **`attach()` 자신의 코드로 잰다.** `decide` 콜백은 저장소가 허브 락을 포함한 모든
    락을 잡은 **뒤**에만 불린다(포트 docstring) — 그래서 콜백 안에서 신호를 보내고
    풀어줄 때까지 기다리면, 타이밍에 기대지 않고도 "지금 attach 의 트랜잭션이 실제
    코드가 건 허브 락을 쥐고 있다"는 사실을 확정할 수 있다. 그 창 안에서 `announce`
    를 (다른 새 MAC 으로) 실행해, 허브 락이 그것을 막는지를 잰다 — 막히면 그 시간
    안에 못 끝나 단언이 빨개진다. 허브 락은 `finally` 로 반드시 풀어, 단언이 실패해도
    다음 테스트의 픽스처 정리가 안 걸리게 한다.
    """

    def test_announce_completes_while_attach_still_holds_the_hub_lock(self, engine):
        mac_for_attach = _node_mac(90)
        mac_for_announce = _node_mac(91)
        _register_node_device(engine, mac_for_attach)
        _register_node_device(engine, mac_for_announce)

        attach_holds_the_lock = threading.Event()
        release_attach = threading.Event()
        attach_result: dict[str, object] = {}

        def _decide_and_hold(facts: NodeAttachFacts) -> Node:
            # 이 콜백이 불렸다는 것 자체가 `attach()` 의 실제 코드가 허브 락을 이미
            # 잡았다는 증거다 — 그 순간을 신호로 announce 를 시작시킨다.
            attach_holds_the_lock.set()
            release_attach.wait(timeout=15)
            return Node.place(
                hub_id=HUB_A_ID,
                mac_address=mac_for_attach,
                node_type="SENSOR_NODE",
                now=datetime.now(timezone.utc),
            )

        def _attach():
            try:
                repo = _repo(engine)
                node = repo.attach(
                    store_id=STORE_ID,
                    hub_id=HUB_A_ID,
                    mac_address=mac_for_attach,
                    decide=_decide_and_hold,
                )
                attach_result["node"] = node
            except BaseException as exc:  # noqa: BLE001 - 스레드에서 삼키면 초록으로 위장된다
                attach_result["error"] = exc
            finally:
                # decide 진입 전에 죽었어도 대기 쪽이 안 걸리게 신호는 반드시 켠다.
                attach_holds_the_lock.set()

        attacher = threading.Thread(target=_attach)
        attacher.start()
        try:
            assert attach_holds_the_lock.wait(timeout=10), "attach 가 허브 락을 못 잡았다"

            announce_done = threading.Event()
            announce_result: dict[str, object] = {}

            def _announce():
                try:
                    repo = _repo(engine)
                    now = datetime.now(timezone.utc)
                    result = repo.announce(
                        Node.provision(
                            hub_id=HUB_A_ID, mac_address=mac_for_announce, node_type="SENSOR_NODE", now=now
                        )
                    )
                    announce_result["node"] = result
                except BaseException as exc:  # noqa: BLE001
                    announce_result["error"] = exc
                finally:
                    announce_done.set()

            announcer = threading.Thread(target=_announce)
            announcer.start()
            announcer.join(timeout=5)

            assert announce_done.is_set(), (
                "announce 가 attach 의 허브 락이 풀리기 전에 안 끝났다 — attach 의 허브 락이 "
                "FOR UPDATE 로 되돌아가 FOR KEY SHARE(FK)와 충돌하고 있다는 뜻이다"
                "(옛 AB-BA 교착 조건)"
            )
            assert "error" not in announce_result, f"announce 가 실패했다: {announce_result['error']!r}"
        finally:
            release_attach.set()
            attacher.join(timeout=15)

        assert "error" not in attach_result, f"attach 가 실패했다: {attach_result['error']!r}"
        assert attach_result["node"].hub_id == HUB_A_ID

        with engine.connect() as conn:
            count = conn.execute(
                text("select count(*) from nodes where mac_address in (:m1, :m2)"),
                {"m1": mac_for_attach, "m2": mac_for_announce},
            ).scalar_one()
        assert count == 2


class TestAttachVsAnnounceSameMacRace:
    """같은 새 MAC 을 두고 `attach` 와 `announce` 가 겹치면 결말이 결정적이다.

    `TestAttachHubLockDoesNotDeadlockWithAnnounce` 는 서로 다른 MAC 으로 교착이
    안 남을 재는데, 이 클래스는 **같은** MAC 으로 겹칠 때 누가 이기는지를 잰다.
    `attach` 는 허브 락을 잡은 뒤 그 MAC 의 `nodes` 행을 `FOR UPDATE` 로 거는데,
    아직 없는 행이라 0행 락(아무것도 안 잠근다)이다 — 그래서 `announce` 의 INSERT
    는 안 막히고 먼저 커밋될 수 있다. 그 뒤 `attach` 가 자기 몫 `INSERT … ON CONFLICT
    (mac_address) DO NOTHING` 을 시도하면 이미 있는 행이라 0행이 되어
    `NODE_PLACEMENT_CONFLICT` 다 — `announce` 는 성공하고 행은 하나만 남는다.
    """

    def test_attach_loses_to_announce_on_the_same_new_mac(self, engine):
        mac = _node_mac(92)
        _register_node_device(engine, mac)

        attach_holds_the_lock = threading.Event()
        release_attach = threading.Event()
        attach_result: dict[str, object] = {}

        def _decide_and_hold(facts: NodeAttachFacts) -> Node:
            # attach 가 허브 락을 이미 잡은 뒤 announce 를 풀어준다 — announce 의
            # INSERT 가 그 사이 커밋되게 하려는 것이다.
            attach_holds_the_lock.set()
            release_attach.wait(timeout=15)
            return Node.place(
                hub_id=HUB_A_ID, mac_address=mac, node_type="SENSOR_NODE", now=datetime.now(timezone.utc)
            )

        def _attach():
            try:
                repo = _repo(engine)
                node = repo.attach(
                    store_id=STORE_ID, hub_id=HUB_A_ID, mac_address=mac, decide=_decide_and_hold
                )
                attach_result["node"] = node
            except BaseException as exc:  # noqa: BLE001 - 스레드에서 삼키면 초록으로 위장된다
                attach_result["error"] = exc
            finally:
                attach_holds_the_lock.set()

        attacher = threading.Thread(target=_attach)
        attacher.start()
        try:
            assert attach_holds_the_lock.wait(timeout=10), "attach 가 허브 락을 못 잡았다"

            announce_done = threading.Event()
            announce_result: dict[str, object] = {}

            def _announce():
                try:
                    repo = _repo(engine)
                    result = repo.announce(
                        Node.provision(
                            hub_id=HUB_A_ID,
                            mac_address=mac,
                            node_type="SENSOR_NODE",
                            now=datetime.now(timezone.utc),
                        )
                    )
                    announce_result["node"] = result
                except BaseException as exc:  # noqa: BLE001
                    announce_result["error"] = exc
                finally:
                    announce_done.set()

            announcer = threading.Thread(target=_announce)
            announcer.start()
            announcer.join(timeout=5)

            assert announce_done.is_set(), (
                "announce 가 attach 의 허브 락이 풀리기 전에 안 끝났다 — 아직 없는 MAC 의 "
                "`FOR UPDATE` 가 0행 락이 아니게 됐다는 뜻이다"
            )
            assert "error" not in announce_result, f"announce 가 실패했다: {announce_result['error']!r}"
            assert announce_result["node"] is not None
        finally:
            release_attach.set()
            attacher.join(timeout=15)

        assert "error" in attach_result, "attach 가 경합에서 졌어야 하는데 성공했다"
        assert attach_result["error"].error_code is DeviceErrorCode.NODE_PLACEMENT_CONFLICT

        with engine.connect() as conn:
            rows = conn.execute(
                text("select hub_id from nodes where mac_address = :mac"), {"mac": mac}
            ).all()
        assert len(rows) == 1, "같은 MAC 으로 행이 두 개 생기면 안 된다"
        assert rows[0].hub_id == HUB_A_ID  # announce 가 심은 행 그대로


class TestDetach:
    def test_a_never_reported_node_is_detached_not_deleted(self, engine):
        mac = _node_mac(30)
        _register_node_device(engine, mac)
        node_id = _insert_node(engine, hub_id=HUB_A_ID, mac=mac, last_seen_at=None)
        repo = _repo(engine)

        result = repo.detach(store_id=STORE_ID, hub_id=HUB_A_ID, node_id=node_id, decide=_decide_detach)

        assert result.node_id == node_id
        assert result.unpaired_aircon_id is None
        with engine.connect() as conn:
            row = conn.execute(
                text("select hub_id, aircon_id from nodes where id = :id"), {"id": str(node_id)}
            ).one()
        assert row.hub_id is None
        assert row.aircon_id is None

    def test_a_reported_node_is_also_detached_and_history_survives(self, engine):
        mac = _node_mac(31)
        _register_node_device(engine, mac)
        node_id = _insert_node(engine, hub_id=HUB_A_ID, mac=mac, last_seen_at=datetime.now(timezone.utc))
        with engine.begin() as conn:
            conn.execute(
                text(
                    "insert into sensor_readings (id, measured_at, node_id, temperature) "
                    "values (:id, now(), :node_id, 24.0)"
                ),
                {"id": str(uuid4()), "node_id": str(node_id)},
            )
        repo = _repo(engine)

        result = repo.detach(store_id=STORE_ID, hub_id=HUB_A_ID, node_id=node_id, decide=_decide_detach)

        assert result.node_id == node_id
        with engine.connect() as conn:
            row = conn.execute(text("select hub_id from nodes where id = :id"), {"id": str(node_id)}).one()
            reading_count = conn.execute(
                text("select count(*) from sensor_readings where node_id = :id"), {"id": str(node_id)}
            ).scalar_one()
        assert row.hub_id is None
        assert reading_count == 1  # 리딩은 안 사라진다

    def test_unpairs_the_aircon_and_reports_it(self, engine):
        mac = _node_mac(32)
        _register_node_device(engine, mac)
        aircon_id = _insert_aircon(engine, store_id=STORE_ID)
        node_id = _insert_node(engine, hub_id=HUB_A_ID, mac=mac, last_seen_at=None, aircon_id=aircon_id)
        repo = _repo(engine)

        result = repo.detach(store_id=STORE_ID, hub_id=HUB_A_ID, node_id=node_id, decide=_decide_detach)

        assert result.unpaired_aircon_id == aircon_id
        with engine.connect() as conn:
            row = conn.execute(
                text("select hub_id, aircon_id from nodes where id = :id"), {"id": str(node_id)}
            ).one()
        assert row.hub_id is None
        assert row.aircon_id is None

    def test_a_node_belonging_to_a_different_hub_is_not_connected(self, engine):
        mac = _node_mac(34)
        _register_node_device(engine, mac)
        node_id = _insert_node(engine, hub_id=HUB_A_ID, mac=mac, last_seen_at=None)
        repo = _repo(engine)

        with pytest.raises(AppException) as exc:
            repo.detach(store_id=STORE_ID, hub_id=HUB_B_ID, node_id=node_id, decide=_decide_detach)

        assert exc.value.error_code is DeviceErrorCode.NODE_NOT_CONNECTED
        with engine.connect() as conn:
            row = conn.execute(text("select hub_id from nodes where id = :id"), {"id": str(node_id)}).one()
        assert row.hub_id == HUB_A_ID  # 안 바뀌었다

    def test_a_detached_node_can_be_placed_again(self, engine):
        """뗀 노드도 다시 배치할 수 있다 — 무소속 허브가 아니라 무소속 **노드** 경로다."""
        mac = _node_mac(36)
        _register_node_device(engine, mac)
        node_id = _insert_node(engine, hub_id=HUB_A_ID, mac=mac, last_seen_at=None)
        repo = _repo(engine)
        repo.detach(store_id=STORE_ID, hub_id=HUB_A_ID, node_id=node_id, decide=_decide_detach)
        now = datetime.now(timezone.utc)

        node = repo.attach(
            store_id=STORE_ID,
            hub_id=HUB_B_ID,
            mac_address=mac,
            decide=lambda facts: _decide_move_if_same_store(facts, hub_id=HUB_B_ID, mac=mac, now=now),
        )

        assert node.id == node_id
        assert node.hub_id == HUB_B_ID


class TestAnnounceDoesNotStealAnotherHubsNode:
    """존재 보장이 소속까지 덮지 않는다."""

    def test_first_report_from_an_unknown_mac_creates_the_row(self, engine):
        mac = _node_mac(40)
        _register_node_device(engine, mac)
        repo = _repo(engine)

        result = repo.announce(
            Node.provision(
                hub_id=HUB_A_ID, mac_address=mac, node_type="SENSOR_NODE", now=datetime.now(timezone.utc)
            )
        )

        assert result is not None
        assert result.hub_id == HUB_A_ID

    def test_reannouncing_from_the_same_hub_updates_the_row(self, engine):
        mac = _node_mac(41)
        _register_node_device(engine, mac)
        node_id = _insert_node(engine, hub_id=HUB_A_ID, mac=mac, last_seen_at=None)
        repo = _repo(engine)

        result = repo.announce(
            Node.provision(
                hub_id=HUB_A_ID, mac_address=mac, node_type="SENSOR_NODE", now=datetime.now(timezone.utc)
            )
        )

        assert result is not None
        assert result.id == node_id
        assert result.last_seen_at is not None

    def test_reannouncing_from_a_different_hub_returns_none_and_does_not_move_the_node(self, engine):
        mac = _node_mac(42)
        _register_node_device(engine, mac)
        node_id = _insert_node(engine, hub_id=HUB_A_ID, mac=mac, last_seen_at=None)
        repo = _repo(engine)

        result = repo.announce(
            Node.provision(
                hub_id=HUB_B_ID, mac_address=mac, node_type="SENSOR_NODE", now=datetime.now(timezone.utc)
            )
        )

        assert result is None
        with engine.connect() as conn:
            row = (
                conn.execute(text("select hub_id from nodes where id = :id"), {"id": str(node_id)})
                .mappings()
                .one()
            )
        assert row["hub_id"] == HUB_A_ID  # 소속이 안 바뀌었다

    def test_reannouncing_an_unassigned_node_returns_none_and_stays_unassigned(self, engine):
        """뗀 노드(`hub_id IS NULL`)도 보고로 소속이 안 채워진다 — 사람의 배치로만 채워진다."""
        mac = _node_mac(43)
        _register_node_device(engine, mac)
        node_id = _insert_node(engine, hub_id=HUB_A_ID, mac=mac, last_seen_at=None)
        repo = _repo(engine)
        repo.detach(store_id=STORE_ID, hub_id=HUB_A_ID, node_id=node_id, decide=_decide_detach)

        result = repo.announce(
            Node.provision(
                hub_id=HUB_A_ID, mac_address=mac, node_type="SENSOR_NODE", now=datetime.now(timezone.utc)
            )
        )

        assert result is None
        with engine.connect() as conn:
            row = conn.execute(text("select hub_id from nodes where id = :id"), {"id": str(node_id)}).one()
        assert row.hub_id is None  # 여전히 무소속이다


class TestStoreBoundaryIsClosedInTheAtomic:
    """매장 경계가 usecase 확인만이 아니라 원자 안에서도 닫혀 있는지 잰다.

    usecase의 사전 확인과 원자의 락 획득 사이에 허브가 다른 매장으로 옮겨지면 옛
    store_id 요청이 다른 매장 상태를 바꿀 수 있는 창이 생긴다 — 그래서 `attach`·
    `detach` 둘 다 `store_id`를 받아 `hubs` 락 술어에 직접 건다.
    """

    def test_attach_with_the_wrong_store_id_is_hub_not_found(self, engine):
        mac = _node_mac(50)
        _register_node_device(engine, mac)
        repo = _repo(engine)
        other_store_id = uuid4()

        with pytest.raises(AppException) as exc:
            repo.attach(
                store_id=other_store_id,
                hub_id=HUB_A_ID,
                mac_address=mac,
                decide=lambda facts: _place_or_return_existing(facts, hub_id=HUB_A_ID, mac=mac),
            )

        assert exc.value.error_code is DeviceErrorCode.HUB_NOT_FOUND
        with engine.connect() as conn:
            count = conn.execute(
                text("select count(*) from nodes where mac_address = :mac"), {"mac": mac}
            ).scalar_one()
        assert count == 0, "잘못된 store_id 면 노드 행이 생기면 안 된다"

    def test_detach_with_the_wrong_store_id_is_hub_not_found(self, engine):
        mac = _node_mac(51)
        _register_node_device(engine, mac)
        node_id = _insert_node(engine, hub_id=HUB_A_ID, mac=mac, last_seen_at=None)
        repo = _repo(engine)
        other_store_id = uuid4()

        with pytest.raises(AppException) as exc:
            repo.detach(store_id=other_store_id, hub_id=HUB_A_ID, node_id=node_id, decide=_decide_detach)

        assert exc.value.error_code is DeviceErrorCode.HUB_NOT_FOUND
        with engine.connect() as conn:
            row = conn.execute(text("select hub_id from nodes where id = :id"), {"id": str(node_id)}).one()
        assert row.hub_id == HUB_A_ID, "잘못된 store_id 면 아무것도 안 바뀐다"

    def test_detach_waits_for_the_hub_row_locked_elsewhere(self, engine):
        """`detach` 가 hubs 행을 실제로 잠그는지 시간으로 증명한다.

        `test_attach_waits_for_the_devices_row_locked_by_a_concurrent_retire` 와 같은
        시간-측정 틀을 쓴다.
        """
        _HOLD = 0.5
        mac = _node_mac(52)
        _register_node_device(engine, mac)
        node_id = _insert_node(engine, hub_id=HUB_A_ID, mac=mac, last_seen_at=None)
        held = threading.Event()
        failures: list[BaseException] = []
        elapsed: dict[str, float] = {}

        def _hold_the_hub_row():
            try:
                with engine.connect() as conn:
                    with conn.begin():
                        conn.execute(
                            text("select id from hubs where id = :id for update"),
                            {"id": str(HUB_A_ID)},
                        )
                        held.set()
                        time.sleep(_HOLD)
            except BaseException as exc:  # noqa: BLE001 - 스레드에서 삼키면 초록으로 위장된다
                failures.append(exc)
                held.set()

        holder = threading.Thread(target=_hold_the_hub_row)
        holder.start()
        try:
            assert held.wait(timeout=10), "A 가 hubs 행을 못 잡았다"
            repo = _repo(engine)
            started = time.monotonic()
            result = repo.detach(store_id=STORE_ID, hub_id=HUB_A_ID, node_id=node_id, decide=_decide_detach)
            elapsed["detach"] = time.monotonic() - started
        finally:
            holder.join(timeout=10)

        assert failures == [], f"락을 쥔 스레드가 터졌다: {failures}"
        assert elapsed["detach"] >= _HOLD * 0.6, (
            f"detach 가 `FOR UPDATE` 로 잡힌 hubs 행을 기다리지 않았다(소요 {elapsed['detach']:.3f}s)"
        )
        assert result.node_id == node_id


def _decide_move_if_same_store(facts: NodeAttachFacts, *, hub_id: UUID, mac: str, now) -> Node:
    """`NodePlacementService.attach` 의 이동 판정을 실 DB 로 재현한다.

    `existing_hub_store_id is None`(무소속 허브, `HUB_D`)도 "다른 매장"이 아니라 이동
    허용으로 접는다. 실 도메인(`NodePlacementService.attach` 의 `decide`)과 같은 조건이다.
    """
    if facts.existing is not None and facts.existing.hub_id == hub_id:
        return facts.existing
    if facts.existing is not None:
        if facts.existing_hub_store_id not in (None, STORE_ID, OTHER_STORE_ID):
            raise AssertionError("테스트 헬퍼가 예상 못한 store_id 를 받았다")
        target_store = STORE_ID if hub_id in (HUB_A_ID, HUB_B_ID) else OTHER_STORE_ID
        if facts.existing_hub_store_id is not None and facts.existing_hub_store_id != target_store:
            raise AppException(DeviceErrorCode.NODE_PLACED_ON_OTHER_HUB)
        return facts.existing.model_copy(update={"hub_id": hub_id, "updated_at": now})
    return Node.place(hub_id=hub_id, mac_address=mac, node_type="SENSOR_NODE", now=now)


class TestAttachMovesANodeBetweenHubsInTheSameStore:
    """같은 매장 안에서는 배치가 노드를 옮긴다(실 DB)."""

    def test_moving_updates_hub_id_in_place_and_preserves_history(self, engine):
        mac = _node_mac(60)
        _register_node_device(engine, mac)
        node_id = _insert_node(engine, hub_id=HUB_A_ID, mac=mac, last_seen_at=datetime.now(timezone.utc))
        with engine.begin() as conn:
            conn.execute(
                text(
                    "insert into sensor_readings (id, node_id, temperature, measured_at) "
                    "values (:id, :node_id, 24.0, now())"
                ),
                {"id": str(uuid4()), "node_id": str(node_id)},
            )
        repo = _repo(engine)
        now = datetime.now(timezone.utc)

        node = repo.attach(
            store_id=STORE_ID,
            hub_id=HUB_B_ID,
            mac_address=mac,
            decide=lambda facts: _decide_move_if_same_store(facts, hub_id=HUB_B_ID, mac=mac, now=now),
        )

        assert node.id == node_id  # 같은 행 — 새로 만든 게 아니다
        assert node.hub_id == HUB_B_ID
        with engine.connect() as conn:
            row = conn.execute(text("select hub_id from nodes where id = :id"), {"id": str(node_id)}).one()
            reading_count = conn.execute(
                text("select count(*) from sensor_readings where node_id = :id"), {"id": str(node_id)}
            ).scalar_one()
        assert row.hub_id == HUB_B_ID
        assert reading_count == 1  # 이력이 안 사라졌다
        # 옛 허브(A) 목록에서 빠지고 새 허브(B) 목록에 들어갔다.
        assert mac.upper() not in [m.mac_address for m in repo.list_member_macs(HUB_A_ID)]
        assert mac.upper() in [m.mac_address for m in repo.list_member_macs(HUB_B_ID)]

    def test_moving_from_an_unassigned_hub_is_allowed(self, engine):
        """`store_id IS NULL`인 허브(무소속)에서도 노드를 옮길 수 있어야 한다.

        `existing_hub_store_id`(None)를 목표 `store_id`(NULL 아님)와 `!=` 로 접으면
        "다른 매장"으로 오판한다 — 그러면 그 노드는 새 허브에 배치도(409) 되돌리기도
        (미보고가 아니면 안 됨) 안 되는 교착에 빠진다.
        """
        mac = _node_mac(64)
        _register_node_device(engine, mac)
        node_id = _insert_node(engine, hub_id=HUB_D_ID, mac=mac, last_seen_at=datetime.now(timezone.utc))
        repo = _repo(engine)
        now = datetime.now(timezone.utc)

        node = repo.attach(
            store_id=STORE_ID,
            hub_id=HUB_A_ID,
            mac_address=mac,
            decide=lambda facts: _decide_move_if_same_store(facts, hub_id=HUB_A_ID, mac=mac, now=now),
        )

        assert node.id == node_id
        assert node.hub_id == HUB_A_ID
        assert mac.upper() not in [m.mac_address for m in repo.list_member_macs(HUB_D_ID)]
        assert mac.upper() in [m.mac_address for m in repo.list_member_macs(HUB_A_ID)]

    def test_moving_across_stores_is_rejected_by_decide_and_nothing_changes(self, engine):
        """`decide` 가 다른 매장이라고 판단해 거절하면 hub_id 가 안 바뀐다."""
        mac = _node_mac(61)
        _register_node_device(engine, mac)
        node_id = _insert_node(engine, hub_id=HUB_A_ID, mac=mac, last_seen_at=None)
        repo = _repo(engine)
        now = datetime.now(timezone.utc)

        with pytest.raises(AppException) as exc:
            repo.attach(
                store_id=OTHER_STORE_ID,
                hub_id=HUB_C_ID,
                mac_address=mac,
                decide=lambda facts: _decide_move_if_same_store(facts, hub_id=HUB_C_ID, mac=mac, now=now),
            )

        assert exc.value.error_code is DeviceErrorCode.NODE_PLACED_ON_OTHER_HUB
        with engine.connect() as conn:
            row = conn.execute(text("select hub_id from nodes where id = :id"), {"id": str(node_id)}).one()
        assert row.hub_id == HUB_A_ID  # 안 옮겨졌다

    def test_two_opposite_direction_moves_do_not_deadlock(self, engine):
        """A→B 이동과 B→A 이동이 동시에 와도 교착 없이 둘 다 끝난다(id 오름차순 락)."""
        mac_1, mac_2 = _node_mac(62), _node_mac(63)
        _register_node_device(engine, mac_1)
        _register_node_device(engine, mac_2)
        _insert_node(engine, hub_id=HUB_A_ID, mac=mac_1, last_seen_at=None)
        _insert_node(engine, hub_id=HUB_B_ID, mac=mac_2, last_seen_at=None)
        start = threading.Barrier(2)
        results: dict[str, object] = {}

        def _move(key: str, mac: str, target_hub: UUID):
            repo = _repo(engine)
            now = datetime.now(timezone.utc)
            start.wait(timeout=10)
            try:
                node = repo.attach(
                    store_id=STORE_ID,
                    hub_id=target_hub,
                    mac_address=mac,
                    decide=lambda facts: _decide_move_if_same_store(
                        facts, hub_id=target_hub, mac=mac, now=now
                    ),
                )
                results[key] = ("ok", node.hub_id)
            except AppException as exc:
                results[key] = ("error", exc.error_code)

        threads = [
            threading.Thread(target=_move, args=("t1", mac_1, HUB_B_ID)),  # A → B
            threading.Thread(target=_move, args=("t2", mac_2, HUB_A_ID)),  # B → A
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)

        assert results["t1"] == ("ok", HUB_B_ID)
        assert results["t2"] == ("ok", HUB_A_ID)

    def test_the_lower_id_hub_is_locked_before_the_higher_id_one_regardless_of_which_is_the_target(
        self, engine
    ):
        """위 교착 테스트는 실제로 잠금 **순서**를 못 잰다.

        `threading.Barrier` 로 두 스레드를 "거의 동시에" 출발시키는 것만으로는, 한
        문장짜리 `SELECT ... WHERE id IN (...) FOR UPDATE` 가 두 행을 순식간에 다
        잠가버려서 순서 버그(대상 허브를 먼저 잠그고 엿본 허브를 나중에 잠그는 것)가
        내는 교착이 타이밍에 따라 재현되지 않을 수 있다.

        이 테스트는 타이밍에 기대지 않는다. HUB_A < HUB_B(id 값)이므로, 보조 스레드가
        **HUB_B(높은 id)를 먼저 잠그고 쥐고 있는 동안** HUB_A→HUB_B 이동(target=HUB_B,
        peeked=HUB_A)을 시작시킨다. 오름차순으로 잠근다면 이 이동은 **HUB_A 를 먼저
        잠그고**(경합 없음, 바로 성공) 그다음 HUB_B 를 기다리며 블록돼야 한다 — 그래서
        이동이 블록된 그 순간 HUB_A 는 이미 그 이동의 트랜잭션이 쥐고 있어야 한다.
        제3의 연결로 HUB_A 를 `FOR UPDATE NOWAIT` 로 찔러 그것을 직접 확인한다:
        이미 잠겨 있으면(NOWAIT 실패) 오름차순이 맞다는 뜻이고, 안 잠겨 있으면
        (NOWAIT 성공) 이동이 HUB_B(대상)를 먼저 잡으려 했다는 뜻이다 — 잠금 순서가
        뒤집힌 회귀다.
        """
        assert HUB_A_ID < HUB_B_ID  # 아래 추론 전체가 이 대소 관계에 기댄다
        mac = _node_mac(66)
        _register_node_device(engine, mac)
        _insert_node(engine, hub_id=HUB_A_ID, mac=mac, last_seen_at=None)
        holding_high = threading.Event()
        release_high = threading.Event()
        holder_failures: list[BaseException] = []

        def _hold_the_higher_id_hub():
            try:
                with engine.connect() as conn:
                    with conn.begin():
                        conn.execute(
                            text("select id from hubs where id = :id for update"),
                            {"id": str(HUB_B_ID)},
                        )
                        holding_high.set()
                        release_high.wait(timeout=10)
            except BaseException as exc:  # noqa: BLE001 - 스레드에서 삼키면 초록으로 위장된다
                holder_failures.append(exc)
                holding_high.set()

        holder = threading.Thread(target=_hold_the_higher_id_hub)
        holder.start()

        attach_done = threading.Event()
        attach_result: dict[str, object] = {}

        def _move_low_to_high():
            try:
                repo = _repo(engine)
                now = datetime.now(timezone.utc)
                node = repo.attach(
                    store_id=STORE_ID,
                    hub_id=HUB_B_ID,
                    mac_address=mac,
                    decide=lambda facts: _decide_move_if_same_store(facts, hub_id=HUB_B_ID, mac=mac, now=now),
                )
                attach_result["node"] = node
            except BaseException as exc:  # noqa: BLE001
                attach_result["error"] = exc
            finally:
                attach_done.set()

        try:
            assert holding_high.wait(timeout=10), "보조 스레드가 HUB_B 를 못 잠갔다"
            mover = threading.Thread(target=_move_low_to_high)
            mover.start()
            # 이동이 (오름차순이든 아니든) HUB_B 대기 상태에 들어갈 시간을 준다 — HUB_A
            # 락 시도는 같은 문장 안에서 그보다 훨씬 먼저 끝나므로 이 정도면 충분하다.
            time.sleep(0.3)
            assert not attach_done.is_set(), "이동이 HUB_B 대기 없이 끝나 버렸다 — 보조 락이 안 걸렸다"

            with engine.connect() as probe_conn:
                with probe_conn.begin():
                    try:
                        probe_conn.execute(
                            text("select id from hubs where id = :id for update nowait"),
                            {"id": str(HUB_A_ID)},
                        )
                        hub_a_was_free = True
                    except OperationalError:
                        hub_a_was_free = False
        finally:
            release_high.set()
            holder.join(timeout=10)
            attach_done.wait(timeout=10)
            mover.join(timeout=10)

        assert holder_failures == [], f"보조 락 스레드가 터졌다: {holder_failures}"
        assert not hub_a_was_free, (
            "이동이 HUB_B(높은 id) 를 기다리는 동안에도 HUB_A(낮은 id) 를 안 잠그고 "
            "있었다 — 락 순서가 id 오름차순이 아니라 대상 허브를 먼저 잠그고 있다는 뜻이다"
        )
        assert "error" not in attach_result, attach_result.get("error")
        assert attach_result["node"].hub_id == HUB_B_ID


class TestADetachedNodeIsSafeEverywhereItAppears:
    """`hub_id IS NULL` 노드가 지나가는 조회·명령 게이트가 안 터지는지 실 DB 로 잰다."""

    def test_the_command_gate_cleanly_rejects_it(self, engine):
        mac = _node_mac(70)
        _register_node_device(engine, mac)
        node_id = _insert_node(engine, hub_id=HUB_A_ID, mac=mac, last_seen_at=None)
        repo = _repo(engine)
        repo.detach(store_id=STORE_ID, hub_id=HUB_A_ID, node_id=node_id, decide=_decide_detach)

        node = repo.find_by(mac_address=mac)

        assert node is not None
        assert node.hub_id is None
        assert node.belongs_to_hub(HUB_A_ID) is False  # NodeService 의 명령 게이트가 여기서 막는다

    def test_find_hub_with_nodes_excludes_it_without_crashing(self, engine):
        mac = _node_mac(71)
        _register_node_device(engine, mac)
        node_id = _insert_node(engine, hub_id=HUB_A_ID, mac=mac, last_seen_at=None)
        repo = _repo(engine)
        repo.detach(store_id=STORE_ID, hub_id=HUB_A_ID, node_id=node_id, decide=_decide_detach)
        queries = PostgresDeviceQueries(sessionmaker(engine))

        view = queries.find_hub_with_nodes(STORE_ID, HUB_A_ID)

        assert view is not None
        assert all(n.id != node_id for n in view.nodes)  # 무소속이라 그 허브 목록엔 없다


class TestAirconRequiresHubCheckConstraint:
    """CHECK `ck_nodes_aircon_requires_hub` — 무소속(hub_id NULL) 노드는 페어링도 못 가진다."""

    def test_inserting_an_unassigned_node_with_a_pairing_is_rejected(self, engine):
        mac = _node_mac(72)
        _register_node_device(engine, mac)
        aircon_id = _insert_aircon(engine, store_id=STORE_ID)

        with pytest.raises(IntegrityError, match="ck_nodes_aircon_requires_hub"):
            with engine.begin() as conn:
                conn.execute(
                    text(
                        """
                        insert into nodes
                            (id, hub_id, aircon_id, mac_address, node_type, firmware_version, status)
                        values (:id, NULL, :aircon_id, :mac, 'SENSOR_NODE', '1.0.0', 'ONLINE')
                        """
                    ),
                    {"id": str(uuid4()), "aircon_id": str(aircon_id), "mac": mac},
                )

    def test_detaching_a_paired_node_stays_within_the_constraint(self, engine):
        """정상 경로(`detach`)는 hub_id·aircon_id 를 한 UPDATE 로 함께 비워 안 걸린다."""
        mac = _node_mac(73)
        _register_node_device(engine, mac)
        aircon_id = _insert_aircon(engine, store_id=STORE_ID)
        node_id = _insert_node(engine, hub_id=HUB_A_ID, mac=mac, last_seen_at=None, aircon_id=aircon_id)
        repo = _repo(engine)

        result = repo.detach(store_id=STORE_ID, hub_id=HUB_A_ID, node_id=node_id, decide=_decide_detach)

        assert result.unpaired_aircon_id == aircon_id
        node = repo.find_by(mac_address=mac)
        assert node is not None
        assert node.hub_id is None
        assert node.aircon_id is None
