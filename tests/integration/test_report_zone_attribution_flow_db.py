"""저장 → 노드 이동 → 저장 → 조회를 한 번에 거치는 센서 리딩 존 귀속 통합 테스트 (실 DB).

리딩의 존은 저장 순간의 매핑이다. 노드를 다른 매장·존으로 옮겨도, 에어컨을 다른 존으로
옮겨도 옛 리딩은 옛 존(과 그 존의 매장)에 남는다.

각 단계를 따로 재는 그물은 이미 있다 — 저장은 `test_report_pipeline_db.py`, 조회는
`test_sensor_reading_store_scope_db.py`·`test_postgres_reading_series_queries_db.py` 가
리딩을 손 SQL 로 심어 잰다. 여기는 그 사이를 잇는다:

- 리딩은 실제 `ReportService` 가 저장한다. 두 번의 저장이 **같은 인스턴스**를 지나므로
  노드별 존을 인스턴스에 캐시하면 둘째 리딩이 옛 존으로 적혀 빨개진다.
- 노드 이동·페어링·에어컨 존 배정은 레포의 실제 경로(`NodePlacementService`·
  `PairNodesWithAirconUsecase`·`AssignAirconToZoneUsecase`)로 한다. 그 경로가 과거 리딩을
  새 존으로 다시 쓰면 빨개진다.
- 저장이 그 노드의 과거 리딩까지 지금 존으로 덮어써도 옛 존이 비어 빨개진다.

허브 매장 소속과 에어컨 생성은 이 테스트의 주제가 아니라 SQL 로 심는다.

로컬 Postgres 가 없으면 skip. 가드 계약은 `tests/integration/conftest.py` 한 곳에 있다.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.core.adapters.outbound.persistence.queries.postgres_reading_series_queries import (
    PostgresReadingSeriesQueries,
)
from app.core.adapters.outbound.persistence.repositories.postgres_aircon_repository import (
    PostgresAirconRepository,
)
from app.core.adapters.outbound.persistence.repositories.postgres_device_repository import (
    PostgresDeviceRepository,
)
from app.core.adapters.outbound.persistence.repositories.postgres_hub_repository import PostgresHubRepository
from app.core.adapters.outbound.persistence.repositories.postgres_node_repository import (
    PostgresNodeRepository,
)
from app.core.adapters.outbound.persistence.repositories.postgres_telemetry_repository import (
    PostgresTelemetryRepository,
)
from app.core.adapters.outbound.persistence.repositories.postgres_zone_repository import (
    PostgresZoneRepository,
)
from app.core.adapters.outbound.persistence.sqlalchemy_unit_of_work import SqlAlchemyUnitOfWork
from app.core.application.device.node.pair_nodes_with_aircon_usecase import PairNodesWithAirconUsecase
from app.core.application.zone.zone.assign_aircon_to_zone_usecase import AssignAirconToZoneUsecase
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.domain.models.device.enums.node_type import NodeType
from app.core.domain.models.device.values.node_pairing import NodePairing
from app.core.domain.services.device.device_assignment_service import DeviceAssignmentService
from app.core.domain.services.device.hub_whitelist_service import HubWhitelistService
from app.core.domain.services.device.node_placement_service import NodePlacementService
from app.core.domain.services.device.node_service import NodeService
from app.core.domain.services.device.pairing_service import PairingService
from app.core.domain.services.device.registry_gate_service import RegistryGateService
from app.core.domain.services.device.report_service import ReportService
from app.core.ports.contracts.sensor_report import SensorReport

from tests.integration.conftest import DB_URL, make_integration_engine, purge_devices, seed_devices

STORE_A = UUID("019701ce-0000-7000-8000-000002982a01")
STORE_B = UUID("019701ce-0000-7000-8000-000002982a02")
ZONE_A = UUID("019701ce-0000-7000-8000-000002982b01")
ZONE_B = UUID("019701ce-0000-7000-8000-000002982b02")
ZONE_A2 = UUID("019701ce-0000-7000-8000-000002982b03")  # 매장 A 의 둘째 존 — 에어컨 존 이동용
HUB_A = UUID("019701ce-0000-7000-8000-000002982d01")
HUB_B = UUID("019701ce-0000-7000-8000-000002982d02")
AIRCON_A = UUID("019701ce-0000-7000-8000-000002982c01")
AIRCON_B = UUID("019701ce-0000-7000-8000-000002982c02")
# `announce` 게이트가 MAC 을 값객체로 접으므로 canonical 표기여야 한다.
HUB_A_MAC = "9E:1F:00:00:02:01"
HUB_B_MAC = "9E:1F:00:00:02:02"
SENSOR_MAC = "9E:1F:00:00:02:03"
# 감사가 `UUID(admin.member_id)` 로 접으므로 UUID 문자열이어야 한다.
ADMIN = DashboardSession(
    member_id="019701ce-0000-7000-8000-000002982e01", email="it@test.local", is_platform_admin=True
)
HUB_NODE_LIMIT = 12

OLD_TEMPERATURE = 21.0
NEW_TEMPERATURE = 27.0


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
        seed_devices(conn, (HUB_A_MAC, "HUB"), (HUB_B_MAC, "HUB"), (SENSOR_MAC, "SENSOR_NODE"))
        for store_id, name in ((STORE_A, "존 귀속 흐름 매장 A"), (STORE_B, "존 귀속 흐름 매장 B")):
            conn.execute(
                text(
                    """
                    insert into stores (id, name, address, region, store_type, status)
                    values (:id, :name, '주소', '지역', 'CAFE', 'ACTIVE')
                    """
                ),
                {"id": str(store_id), "name": name},
            )
        for zone_id, store_id, name in (
            (ZONE_A, STORE_A, "홀"),
            (ZONE_A2, STORE_A, "주방"),
            (ZONE_B, STORE_B, "라운지"),
        ):
            conn.execute(
                text("insert into zones (id, store_id, name) values (:id, :store_id, :name)"),
                {"id": str(zone_id), "store_id": str(store_id), "name": name},
            )
        for aircon_id, store_id, zone_id in ((AIRCON_A, STORE_A, ZONE_A), (AIRCON_B, STORE_B, ZONE_B)):
            conn.execute(
                text(
                    """
                    insert into aircons (id, store_id, zone_id, name, brand, protocol, rated_kw, status)
                    values (:id, :store_id, :zone_id, '흐름 에어컨', 'WINIA', 'TCL112AC', 2.5, 'ACTIVE')
                    """
                ),
                {"id": str(aircon_id), "store_id": str(store_id), "zone_id": str(zone_id)},
            )
        for hub_id, store_id, mac in ((HUB_A, STORE_A, HUB_A_MAC), (HUB_B, STORE_B, HUB_B_MAC)):
            conn.execute(
                text(
                    """
                    insert into hubs (id, store_id, name, mac_address, firmware_version, status)
                    values (:id, :store_id, '흐름 허브', :mac, '1.0.0', 'ONLINE')
                    """
                ),
                {"id": str(hub_id), "store_id": str(store_id), "mac": mac},
            )


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                delete from sensor_readings
                where node_id in (select id from nodes where mac_address = :mac)
                """
            ),
            {"mac": SENSOR_MAC},
        )
        conn.execute(text("delete from nodes where mac_address = :mac"), {"mac": SENSOR_MAC})
        conn.execute(text("delete from hubs where mac_address in (:a, :b)"), {"a": HUB_A_MAC, "b": HUB_B_MAC})
        # 배치 줄을 지운 뒤 대장 줄 — FK 방향이 그렇다.
        purge_devices(conn, HUB_A_MAC, HUB_B_MAC, SENSOR_MAC)
        for store_id in (STORE_A, STORE_B):
            conn.execute(text("delete from aircons where store_id = :id"), {"id": str(store_id)})
            # 존은 에어컨이 참조하므로 그 뒤다(`aircons.zone_id` FK).
            conn.execute(text("delete from zones where store_id = :id"), {"id": str(store_id)})
            conn.execute(text("delete from stores where id = :id"), {"id": str(store_id)})


class _Flow:
    """한 테스트가 끝까지 쓰는 실제 서비스·저장소 묶음. 서비스 인스턴스는 하나다."""

    def __init__(self, engine):
        session_factory = sessionmaker(engine)
        node_repo = PostgresNodeRepository(session_factory)
        hub_repo = PostgresHubRepository(session_factory)
        aircon_repo = PostgresAirconRepository(session_factory)
        registry_gate = RegistryGateService(PostgresDeviceRepository(session_factory))
        pairing_service = PairingService()

        self.telemetry = PostgresTelemetryRepository(engine)
        self.series = PostgresReadingSeriesQueries(session_factory)
        self.report_service = ReportService(
            telemetry_repository=self.telemetry,
            device_assignment=DeviceAssignmentService(hub_repo, node_repo, registry_gate),
            aircon_repository=aircon_repo,
            unit_of_work=SqlAlchemyUnitOfWork(session_factory),
        )
        # 한도 판정(`addresses_of`)만 쓰고 발행은 안 한다 — 발행은 유즈케이스의 몫이다.
        self.placement = NodePlacementService(
            node_repo,
            registry_gate,
            HubWhitelistService(None, None, command_number_service=None, command_dispatch_service=None),
        )
        self.pair = PairNodesWithAirconUsecase(
            NodeService(node_repo, aircon_repo, hub_repo, pairing_service), pairing_service
        )
        self.assign_zone = AssignAirconToZoneUsecase(PostgresZoneRepository(session_factory), aircon_repo)

    def place_and_pair(self, *, store_id: UUID, hub_id: UUID, aircon_id: UUID) -> UUID:
        node = self.placement.attach(
            store_id=store_id,
            hub_id=hub_id,
            mac_address=SENSOR_MAC,
            limit=HUB_NODE_LIMIT,
            now=datetime.now(timezone.utc),
        ).node
        self.pair.execute(
            admin=ADMIN,
            aircon_id=aircon_id,
            pairings=[NodePairing(node_type=NodeType.SENSOR_NODE, node_id=node.id)],
        )
        return node.id

    def report(self, *, hub_mac: str, temperature: float, measured_at: datetime) -> None:
        self.report_service.process_report(
            SensorReport(
                hub_id=hub_mac,
                node_id=SENSOR_MAC,
                node_type="SENSOR_NODE",
                temperature=temperature,
                humidity=50.0,
                timestamp=measured_at,
            )
        )

    def store_log(self, store_id: UUID) -> list[float]:
        return [r.temperature_c for r in self.telemetry.find_sensor_readings(str(store_id))]

    def zone_chart(
        self, *, store_id: UUID, zone_id: UUID, start: datetime, end: datetime
    ) -> list[float | None]:
        """창 전체를 눈금 하나로 접어 그 구역의 평균 온도 하나를 낸다."""
        buckets = self.series.find_zone_reading_buckets(
            store_id=store_id, zone_id=zone_id, start=start, end=end, bucket=end - start
        )
        return [b.temperature_c for b in buckets]


def test_moving_a_node_to_another_store_leaves_its_past_reading_behind(engine):
    """노드를 매장 A·존 ZA 에서 매장 B·존 ZB 로 옮겨도 옛 리딩은 A·ZA 에 남는다.

    이동은 사람이 하는 그대로다 — 허브 A 에서 떼고(`unplace`, 페어링도 함께 풀린다),
    허브 B 에 붙이고(`attach`), 매장 B 의 에어컨에 페어링한다. 다른 매장 허브에 붙은
    노드는 바로 못 옮긴다(`NODE_PLACED_ON_OTHER_HUB`).
    """
    flow = _Flow(engine)
    now = datetime.now(timezone.utc)
    old_at = now - timedelta(minutes=10)
    new_at = now - timedelta(minutes=5)

    node_id = flow.place_and_pair(store_id=STORE_A, hub_id=HUB_A, aircon_id=AIRCON_A)
    flow.report(hub_mac=HUB_A_MAC, temperature=OLD_TEMPERATURE, measured_at=old_at)

    flow.placement.unplace(store_id=STORE_A, hub_id=HUB_A, node_id=node_id, now=datetime.now(timezone.utc))
    assert flow.place_and_pair(store_id=STORE_B, hub_id=HUB_B, aircon_id=AIRCON_B) == node_id
    flow.report(hub_mac=HUB_B_MAC, temperature=NEW_TEMPERATURE, measured_at=new_at)

    # 조회 A — 대시보드 센서 로그
    assert flow.store_log(STORE_A) == [OLD_TEMPERATURE]
    assert flow.store_log(STORE_B) == [NEW_TEMPERATURE]
    # 조회 B — 모바일 존 차트
    start, end = now - timedelta(hours=1), now + timedelta(minutes=1)
    assert flow.zone_chart(store_id=STORE_A, zone_id=ZONE_A, start=start, end=end) == [OLD_TEMPERATURE]
    assert flow.zone_chart(store_id=STORE_B, zone_id=ZONE_B, start=start, end=end) == [NEW_TEMPERATURE]


def test_moving_an_aircon_to_another_zone_leaves_its_past_reading_behind(engine):
    """에어컨을 같은 매장의 다른 존으로 옮겨도 옛 리딩은 옛 존에 남는다.

    존 재배정은 서버가 물리 이동과 가를 수 없는 설정 변경이다 — 저장 순간 규칙대로 새 존
    차트는 그 시점부터 시작한다. 매장은 같으니 센서 로그에는 둘 다 나온다.
    """
    flow = _Flow(engine)
    now = datetime.now(timezone.utc)
    old_at = now - timedelta(minutes=10)
    new_at = now - timedelta(minutes=5)

    flow.place_and_pair(store_id=STORE_A, hub_id=HUB_A, aircon_id=AIRCON_A)
    flow.report(hub_mac=HUB_A_MAC, temperature=OLD_TEMPERATURE, measured_at=old_at)

    flow.assign_zone.execute(admin=ADMIN, store_id=STORE_A, zone_id=ZONE_A2, aircon_id=AIRCON_A)
    flow.report(hub_mac=HUB_A_MAC, temperature=NEW_TEMPERATURE, measured_at=new_at)

    start, end = now - timedelta(hours=1), now + timedelta(minutes=1)
    assert flow.zone_chart(store_id=STORE_A, zone_id=ZONE_A, start=start, end=end) == [OLD_TEMPERATURE]
    assert flow.zone_chart(store_id=STORE_A, zone_id=ZONE_A2, start=start, end=end) == [NEW_TEMPERATURE]
    assert flow.store_log(STORE_A) == [NEW_TEMPERATURE, OLD_TEMPERATURE]
