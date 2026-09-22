"""기기 대장 재고 목록(`DeviceQueries.list_devices`) 실 DB 통합 테스트.

이 슬롯만 SQL 이 다르다 — 정본 저장소가 `devices` 한 테이블만 보는 반면 여기는 대장에
배치(`hubs`/`nodes`)와 매장(`stores`)을 얹어 네 번 조인하고, 그중 하나는 **같은 테이블을
두 번**(노드의 매장은 상위 허브가 안다) 건다. 조인 하나가 빠져도 파이썬은 안 터지고
`store_name` 만 조용히 `null` 이 되므로, 실 DB 로 재지 않으면 그 누락이 안 보인다.

**파일을 따로 둔 이유**: 이 목록은 전역이라 `devices` 전량을 엔티티로 되세운다. 형제 파일
(`test_postgres_device_repositories_db.py`·`test_report_pipeline_db.py`)의 픽스처는 MAC 을
`IT:000000b1` 처럼 심는데, 그 표기는 `MacAddress` 가 거절한다(대장 PK 라 canonical 강제).
같은 파일에 얹으면 그 픽스처 행 때문에 복원이 터진다 — 여기서는 **canonical MAC 만** 심는다.

가드 계약(스킵/실패 조건)은 `tests/integration/conftest.py` 한 곳에 있다.
"""

from __future__ import annotations

from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.core.adapters.outbound.persistence.queries.postgres_device_queries import PostgresDeviceQueries
from app.core.domain.models.device.enums.device_type import DeviceType

from tests.integration.conftest import DB_URL, make_integration_engine, seed_devices

STORE_ID = UUID("019700ff-0000-7000-8000-0000000000f1")
HUB_ID = UUID("019700ff-0000-7000-8000-0000000000f2")
NODE_ID = UUID("019700ff-0000-7000-8000-0000000000f3")

# canonical 표기만 쓴다 — 대장의 PK 는 값객체를 지나므로 다른 표기는 복원이 거절된다.
HUB_MAC = "FE:00:00:00:00:F2"
NODE_MAC = "FE:00:00:00:00:F3"
SPARE_MAC = "FE:00:00:00:00:F4"  # 창고 — 배치 줄이 없는 대장 줄
RETIRED_MAC = "FE:00:00:00:00:F5"  # 폐기 — `retired_at` 이 찍힌 줄
DETACHED_NODE_MAC = "FE:00:00:00:00:F6"  # 뗀 노드 — nodes 행은 있고 hub_id 만 NULL
DETACHED_NODE_ID = UUID("019700ff-0000-7000-8000-0000000000f6")
ALL_MACS = (HUB_MAC, NODE_MAC, SPARE_MAC, RETIRED_MAC, DETACHED_NODE_MAC)


@pytest.fixture()
def engine():
    engine = make_integration_engine(
        DB_URL,
        required_tables={"devices": "20260813_0001_add_devices"},
    )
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
                values (:id, '재고 통합테스트 매장', '주소', '지역', 'CAFE', 'ACTIVE')
                """
            ),
            {"id": str(STORE_ID)},
        )
        # 물건이 먼저다 — 배치 줄은 대장에 있는 MAC 으로만 선다.
        seed_devices(
            conn,
            (HUB_MAC, "HUB"),
            (NODE_MAC, "SENSOR_NODE"),
            (SPARE_MAC, "IR_NODE"),
            (RETIRED_MAC, "IR_NODE"),
            (DETACHED_NODE_MAC, "SENSOR_NODE"),
        )
        conn.execute(
            text("update devices set retired_at = now() where mac_address = :mac"),
            {"mac": RETIRED_MAC},
        )
        conn.execute(
            text(
                """
                insert into hubs (id, store_id, name, mac_address, firmware_version, status)
                values (:id, :store_id, '재고 IT 허브', :mac, '1.0.0', 'ONLINE')
                """
            ),
            {"id": str(HUB_ID), "store_id": str(STORE_ID), "mac": HUB_MAC},
        )
        conn.execute(
            text(
                """
                insert into nodes (id, aircon_id, hub_id, mac_address, node_type, firmware_version, status)
                values (:id, null, :hub_id, :mac, 'SENSOR_NODE', '1.0.0', 'ONLINE')
                """
            ),
            {"id": str(NODE_ID), "hub_id": str(HUB_ID), "mac": NODE_MAC},
        )
        # 뗀 노드 — nodes 행은 남아 있고 hub_id 만 NULL(관리자가 허브에서 뗐다).
        conn.execute(
            text(
                """
                insert into nodes (id, aircon_id, hub_id, mac_address, node_type, firmware_version, status)
                values (:id, null, null, :mac, 'SENSOR_NODE', '1.0.0', 'ONLINE')
                """
            ),
            {"id": str(DETACHED_NODE_ID), "mac": DETACHED_NODE_MAC},
        )


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("delete from nodes where id = :id"), {"id": str(NODE_ID)})
        conn.execute(text("delete from nodes where id = :id"), {"id": str(DETACHED_NODE_ID)})
        conn.execute(text("delete from hubs where id = :id"), {"id": str(HUB_ID)})
        conn.execute(text("delete from devices where mac_address = any(:macs)"), {"macs": list(ALL_MACS)})
        conn.execute(text("delete from stores where id = :id"), {"id": str(STORE_ID)})


def _inventory(engine, **filters) -> dict[str, tuple]:
    """재고 목록을 `{MAC: (종류, 매장이름)}` 로 접는다.

    전역 목록이라 다른 픽스처가 남긴 물건도 함께 걸릴 수 있다 — 그래서 총계가 아니라
    **이 파일이 심은 MAC 이 들어 있나**로 잰다.
    """
    page = PostgresDeviceQueries(sessionmaker(engine)).list_devices(limit=200, **filters)
    assert page.total >= len(page.items)
    return {
        item.device.mac_address.value: (item.device.device_type.value, item.store_name) for item in page.items
    }


def test_list_devices_carries_the_store_each_thing_is_deployed_to(engine):
    """배치된 물건은 **어느 매장에 있는지**까지 실려 나온다(설계 결정 D9·Q2).

    허브는 자기 행이 매장을 알지만 노드는 모른다 — 노드의 매장은 상위 허브가 쥐고 있어
    (`nodes.hub_id → hubs.store_id`) 조인을 한 번 더 타야 나온다. 그 두 번째 조인이 빠지면
    노드만 조용히 "매장 모름"이 된다.
    """
    found = _inventory(engine)

    assert found[HUB_MAC] == ("HUB", "재고 통합테스트 매장")
    assert found[NODE_MAC] == ("SENSOR_NODE", "재고 통합테스트 매장")


def test_list_devices_filters_by_type_deployment_and_retirement(engine):
    """세 축이 각자 다른 것을 거른다 — 종류·배치 줄의 존재·폐기 표시.

    창고와 폐기를 다른 물건으로 심는다. 둘을 한 물건이 겸하면 `deployed=False` 와
    `retired=True` 가 같은 행을 집어, 두 필터가 실제로 갈리는지가 안 보인다.
    """
    default = _inventory(engine)
    warehouse = _inventory(engine, deployed=False)
    deployed = _inventory(engine, deployed=True)
    ir_only = _inventory(engine, device_type=DeviceType.IR_NODE)
    retired = _inventory(engine, retired=True)

    # 기본은 보유 중만 — 폐기한 물건이 재고를 부풀리지 않는다.
    assert SPARE_MAC in default and RETIRED_MAC not in default
    # 배치 여부는 배치 줄의 존재다. 창고 물건은 매장이 없으니 두 칸이 함께 빈다.
    assert warehouse[SPARE_MAC] == ("IR_NODE", None)
    assert HUB_MAC in deployed and SPARE_MAC not in deployed
    # 뗀 노드(hub_id IS NULL) — nodes 행 자체는 있지만 허브까지 안 이어졌으므로 창고다.
    # `find_device_placement` 와 같은 기준(허브까지 이어진 노드만 배치)이어야 한다.
    assert DETACHED_NODE_MAC in warehouse
    assert DETACHED_NODE_MAC not in deployed
    # 종류 필터는 어휘를 그대로 받는다.
    assert SPARE_MAC in ir_only and HUB_MAC not in ir_only
    # 폐기 필터를 켜면 반대쪽만 보인다.
    assert RETIRED_MAC in retired and SPARE_MAC not in retired


def test_list_devices_counts_beyond_the_page_it_returns(engine):
    """`total` 은 **필터 적용 후 전체 건수**다 — `len(items)` 와 갈린다(설계 결정 D8).

    이것이 봉투를 씌운 이유 자체다. 상한에 딱 닿은 응답을 받은 쪽이 그게 전부인지 잘린
    것인지 못 가르면, 재고 목록은 "몇 대 있나"에 답하지 못한다.
    """
    page = PostgresDeviceQueries(sessionmaker(engine)).list_devices(limit=1)

    assert len(page.items) == 1
    assert page.total >= 3  # 이 파일이 심은 보유 중 물건 셋(허브·노드·창고)
