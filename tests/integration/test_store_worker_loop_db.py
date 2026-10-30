"""저장 워커 한 바퀴 — 실 Postgres + `FakeMessageQueue`.

진입점 조립(`build`) 그대로 띄워 큐에 통 하나를 넣고 `run_once` 한 번 → 행이 생기고 큐가 빈다.
진짜 SQS(ElasticMQ)를 붙인 끝까지 가는 그물은 띄우기 걸음의 `test_store_worker_end_to_end.py` 다.
로컬 Postgres 가 없으면 skip. 가드 계약은 `tests/integration/conftest.py` 한 곳에 있다.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
from sqlalchemy import text
from uuid6 import uuid7

from app.common.config import Settings
from app.core.ports.contracts.queue_message import ReportBatch, ReportItem
from app.entrypoints.store_worker.build import build
from tests.conftest import FakeMessageQueue
from tests.integration.conftest import DB_URL, make_integration_engine, purge_devices, seed_devices

# 게이트가 MAC 을 값객체로 접어 대장을 조회하므로 canonical 표기여야 한다.
HUB_MAC = "9E:1F:00:00:05:01"
SENSOR_MAC = "9E:1F:00:00:05:02"


@pytest.fixture()
def engine():
    engine = make_integration_engine(DB_URL, required_tables={"sensor_readings": "", "devices": ""})
    _cleanup(engine)
    with engine.begin() as conn:
        seed_devices(conn, (HUB_MAC, "HUB"), (SENSOR_MAC, "SENSOR_NODE"))
    yield engine
    _cleanup(engine)
    engine.dispose()


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "delete from sensor_readings where node_id in (select id from nodes where mac_address = :mac)"
            ),
            {"mac": SENSOR_MAC},
        )
        conn.execute(text("delete from nodes where mac_address = :mac"), {"mac": SENSOR_MAC})
        conn.execute(
            text(
                "delete from device_commands where hub_id in (select id from hubs where mac_address = :mac)"
            ),
            {"mac": HUB_MAC},
        )
        conn.execute(text("delete from hubs where mac_address = :mac"), {"mac": HUB_MAC})
        purge_devices(conn, HUB_MAC, SENSOR_MAC)


def _item(raw: dict) -> ReportItem:
    return ReportItem(hub_mac=HUB_MAC, received_at=datetime.now(UTC), raw=json.dumps(raw))


def test_one_round_stores_reports_and_hub_status_then_empties_the_queue(engine):
    report = {"node_id": SENSOR_MAC.lower(), "node_type": "sensor", "temperature": 24.5, "humidity": 40.0}
    queue = FakeMessageQueue()
    queue.enqueue(
        [
            ReportBatch(
                items=[_item(report), _item(report), _item({"type": "hub_status", "free_heap": 1})]
            ).to_json()
        ]
    )
    consumer = build(Settings(database_url=DB_URL), queue)

    consumer.run_once()

    with engine.connect() as conn:
        readings = conn.execute(
            text(
                "select count(*) from sensor_readings"
                " where node_id = (select id from nodes where mac_address = :mac)"
            ),
            {"mac": SENSOR_MAC},
        ).scalar_one()
        hub_seen = conn.execute(
            text("select last_seen_at from hubs where mac_address = :mac"), {"mac": HUB_MAC}
        ).scalar_one()
    assert readings == 2
    assert hub_seen is not None
    assert queue.entries == []


def test_one_round_also_settles_acks_and_records_the_whitelist(engine):
    """ACK 와 whitelist 도 같은 바퀴에서 저장된다 — 모르는 명령의 ACK 는 로그만 남기고 통은 지운다."""
    queue = FakeMessageQueue()
    consumer = build(Settings(database_url=DB_URL), queue)
    # 첫 바퀴: hub_status 로 허브 행을 만든다. 명령은 그 허브를 가리켜야 한다
    queue.enqueue([ReportBatch(items=[_item({"type": "hub_status"})]).to_json()])
    consumer.run_once()
    command_id = uuid7()
    with engine.begin() as conn:
        conn.execute(
            text(
                "insert into device_commands (id, hub_id, command_type, payload, source, status, sent_at)"
                " values (:id, (select id from hubs where mac_address = :mac), 'HUB_STATUS',"
                " '{\"mqtt_cmd_id\": 77}', 'SYSTEM', 'SENT', now())"
            ),
            {"id": command_id, "mac": HUB_MAC},
        )
    queue.enqueue(
        [
            ReportBatch(
                items=[
                    _item({"type": "hub_status", "whitelist": {"phase": "applied"}}),
                    _item({"type": "cmd_ack", "cmd_id": 77, "success": True}),
                    _item({"type": "cmd_ack", "cmd_id": 404, "success": True}),
                ]
            ).to_json()
        ]
    )

    consumer.run_once()

    with engine.connect() as conn:
        status, acked_at = conn.execute(
            text("select status, acked_at from device_commands where id = :id"), {"id": command_id}
        ).one()
        whitelist = conn.execute(
            text("select whitelist_report from hubs where mac_address = :mac"), {"mac": HUB_MAC}
        ).scalar_one()
    assert (status, acked_at is not None) == ("ACKED", True)
    assert whitelist == {"phase": "applied"}
    assert queue.entries == []
