"""MQTT 리포트 → runtime + public 이중기록 파이프라인 통합 테스트 (실 DB).

펌웨어 모커/실허브가 보낼 리포트와 동일한 모양으로 ReportService를 통과시켜
자동등록(upsert) + runtime.sensor_reports + public.sensor_readings 적재를 검증한다.
로컬 Postgres가 없으면 skip.
가드 계약(스킵/실패 조건)은 `tests/integration/conftest.py` 한 곳에 있다.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.core.adapters.outbound.persistence.postgres_hub_repository import PostgresHubRepository
from app.core.adapters.outbound.persistence.postgres_node_repository import PostgresNodeRepository
from app.core.adapters.outbound.persistence.postgres_telemetry_repository import (
    PostgresTelemetryRepository,
)
from app.core.domain.services.device.device_registration_service import DeviceRegistrationService
from app.core.domain.services.device.report_service import ReportService
from app.core.ports.contracts.sensor_report import SensorReport

from tests.integration.conftest import make_integration_engine


DB_URL = "postgresql+psycopg://tempio:tempio@localhost:5432/tempio"

HUB_MAC = "IT:PIPE:HUB:01"
SENSOR_MAC = "IT:PIPE:SENS:01"


@pytest.fixture()
def engine():
    engine = make_integration_engine(DB_URL)
    _cleanup(engine)
    yield engine
    _cleanup(engine)
    engine.dispose()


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
        conn.execute(text("delete from runtime.sensor_reports where hub_id = :mac"), {"mac": HUB_MAC})
        conn.execute(text("delete from nodes where mac_address = :mac"), {"mac": SENSOR_MAC})
        conn.execute(text("delete from hubs where mac_address = :mac"), {"mac": HUB_MAC})


def test_report_flows_into_runtime_and_public(engine):
    repo = PostgresTelemetryRepository(engine)
    session_factory = sessionmaker(engine)
    registration = DeviceRegistrationService(
        PostgresHubRepository(session_factory), PostgresNodeRepository(session_factory)
    )
    service = ReportService(repo=repo, device_registration=registration)

    report = SensorReport(
        hub_id=HUB_MAC,
        node_id=SENSOR_MAC,
        node_type="SENSOR_NODE",
        temperature=24.8,
        humidity=51.0,
        lux=287.0,
        timestamp=datetime.now(timezone.utc),
    )

    service.process_report(report)

    with engine.connect() as conn:
        # 자동등록: 허브/노드 생성
        node_row = (
            conn.execute(
                text("select id, hub_id, status from nodes where mac_address = :mac"), {"mac": SENSOR_MAC}
            )
            .mappings()
            .first()
        )
        assert node_row is not None
        assert node_row["status"] == "ONLINE"

        # runtime 수신 원본
        runtime_count = conn.execute(
            text("select count(*) from runtime.sensor_reports where hub_id = :mac"), {"mac": HUB_MAC}
        ).scalar_one()
        assert runtime_count == 1

        # public 도메인 시계열 (대시보드가 읽는 곳)
        reading = (
            conn.execute(
                text(
                    """
                select temperature, humidity, extra from sensor_readings
                where node_id = :node_id
                """
                ),
                {"node_id": node_row["id"]},
            )
            .mappings()
            .first()
        )
        assert reading is not None
        assert float(reading["temperature"]) == 24.8
        assert float(reading["humidity"]) == 51.0
        assert reading["extra"] == {"illuminance_lux": 287.0}
