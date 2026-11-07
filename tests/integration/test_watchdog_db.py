"""와치독을 진짜 DB · SQS API(ElasticMQ)로 잰다 — `build` 가 조립한 consumer 가 점검 한 통을 받아 안 나간
명령을 수동 명령 큐에 다시 넣는다.

- 기록된 지 60초가 넘은 PENDING 명령 하나 → 수동 명령 큐에 같은 id 로 한 통. 60초가 안 된 명령 ·
  자동 명령은 넣지 않는다
- 끝까지: 점검 한 통 → 와치독 → 수동 명령 큐 → 제어 워커가 허브 토픽으로 보내고 SENT

DB 는 `TEMPIO_TEST_DATABASE_URL`, SQS 는 `TEMPIO_TEST_SQS_ENDPOINT_URL`, MQTT 는 `TEMPIO_TEST_MQTT_HOST`.
없으면 skip, `TEMPIO_REQUIRE_DB=1` · `TEMPIO_REQUIRE_SQS=1` · `TEMPIO_REQUIRE_MQTT=1` 이면 실패한다.
"""

from __future__ import annotations

import asyncio
import json
import os
from datetime import UTC, datetime
from uuid import UUID, uuid4

import aiomqtt
import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.common.config import Settings
from app.common.constants import MQTT_TOPIC_COMMANDS_TEMPLATE
from app.core.adapters.outbound.messaging.mqtt_publisher import MqttPublisher
from app.core.adapters.outbound.persistence.repositories.postgres_device_command_repository import (
    PostgresDeviceCommandRepository,
)
from app.core.adapters.outbound.queue.sqs_job_queue import SqsJobQueue
from app.core.adapters.outbound.queue.sqs_message_queue import SqsMessageQueue, make_sqs_client
from app.core.domain.models.device.device_command import DeviceCommand
from app.core.domain.models.device.enums import CommandSource, CommandType
from app.core.domain.models.device.values.mac_address import MacAddress
from app.core.ports.contracts.control_job import ControlJob, ManualControlJob
from app.core.ports.contracts.watchdog_job import WatchdogJob
from app.entrypoints.control_worker.build import build as build_control_worker
from app.entrypoints.watchdog.build import build
from tests.integration.conftest import DB_URL, make_integration_engine, purge_devices, seed_devices

ENDPOINT_ENV = "TEMPIO_TEST_SQS_ENDPOINT_URL"
REQUIRE_ENV = "TEMPIO_REQUIRE_SQS"

STORE_ID = UUID("019700ff-0000-7000-8000-0000000006a1")
HUB_ID = UUID("019700ff-0000-7000-8000-0000000006c1")
IR_NODE_ID = UUID("019700ff-0000-7000-8000-0000000006d1")
AIRCON_ID = UUID("019700ff-0000-7000-8000-0000000006e1")
HUB_MAC = "6B:00:00:00:06:C1"
IR_NODE_MAC = "6B:00:00:00:06:D1"


def _endpoint_url() -> str:
    url = os.environ.get(ENDPOINT_ENV, "")
    if url:
        return url
    reason = f"{ENDPOINT_ENV} 가 없어 와치독 통합 테스트를 건너뛴다"
    if os.environ.get(REQUIRE_ENV) == "1":
        raise RuntimeError(f"{REQUIRE_ENV}=1 — {reason}")
    pytest.skip(reason)


@pytest.fixture()
def engine():
    engine = make_integration_engine(
        DB_URL, required_tables={"device_commands": "20261107_0001_pending_commands_index"}
    )
    _cleanup(engine)
    with engine.begin() as conn:
        conn.execute(
            text(
                "insert into stores (id, name, address, region, store_type, status) "
                "values (:id, '와치독 매장', '주소', '지역', 'CAFE', 'ACTIVE')"
            ),
            {"id": str(STORE_ID)},
        )
        seed_devices(conn, (HUB_MAC, "HUB"), (IR_NODE_MAC, "IR_NODE"))
        conn.execute(
            text(
                "insert into hubs (id, store_id, name, mac_address, firmware_version, status, last_seen_at) "
                "values (:id, :store, '허브', :mac, '1.0.0', 'ONLINE', now())"
            ),
            {"id": str(HUB_ID), "store": str(STORE_ID), "mac": HUB_MAC},
        )
        conn.execute(
            text(
                "insert into aircons (id, store_id, name, brand, protocol, rated_kw, status) "
                "values (:id, :store, '홀 에어컨', 'WINIA', 'TCL112AC', 2.5, 'ACTIVE')"
            ),
            {"id": str(AIRCON_ID), "store": str(STORE_ID)},
        )
        conn.execute(
            text(
                "insert into nodes (id, aircon_id, hub_id, mac_address, node_type, firmware_version, status, "
                "last_seen_at) values (:id, :aircon, :hub, :mac, 'IR_NODE', '1.0.0', 'ONLINE', now())"
            ),
            {"id": str(IR_NODE_ID), "aircon": str(AIRCON_ID), "hub": str(HUB_ID), "mac": IR_NODE_MAC},
        )
    yield engine
    _cleanup(engine)
    engine.dispose()


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("delete from device_commands where hub_id = :hub"), {"hub": str(HUB_ID)})
        conn.execute(text("delete from nodes where id = :id"), {"id": str(IR_NODE_ID)})
        conn.execute(text("delete from aircons where id = :id"), {"id": str(AIRCON_ID)})
        conn.execute(text("delete from hubs where id = :id"), {"id": str(HUB_ID)})
        purge_devices(conn, HUB_MAC, IR_NODE_MAC)
        conn.execute(text("delete from stores where id = :id"), {"id": str(STORE_ID)})


@pytest.fixture()
def queues():
    client = make_sqs_client(endpoint_url=_endpoint_url(), region="elasticmq", read_timeout_seconds=10)
    urls = [
        client.create_queue(QueueName=f"watchdog-{queue}-{uuid4().hex[:10]}")["QueueUrl"]
        for queue in ("check", "manual", "auto")
    ]
    try:
        yield tuple(SqsMessageQueue(client=client, queue_url=url) for url in urls)
    finally:
        for url in urls:
            client.delete_queue(QueueUrl=url)


def _record(
    engine, *, seconds_ago: int, source: CommandSource = CommandSource.SYSTEM, cmd_id: int = 1
) -> UUID:
    """IR 명령 한 행을 저장소로 기록하고, 기록 시각을 `seconds_ago` 초 전으로 옮긴다. 큐에는 넣지 않는다."""
    command = DeviceCommand.issue(
        command_type=CommandType.IR_SEND,
        payload={"power": True, "temp": 24, "mode": 1},
        source=source,
        now=datetime.now(UTC),
        aircon_id=AIRCON_ID,
        node_id=IR_NODE_ID,
        hub_id=HUB_ID,
        store_id=STORE_ID,
        cmd_id=cmd_id,
        tick_at=datetime.now(UTC) if source is CommandSource.AUTO else None,
    )
    PostgresDeviceCommandRepository(sessionmaker(engine), command_ttl_seconds=600).create(command)
    with engine.begin() as conn:
        conn.execute(
            text(
                "update device_commands set created_at = now() - make_interval(secs => :ago) where id = :id"
            ),
            {"id": str(command.id), "ago": seconds_ago},
        )
    return command.id


def _settings() -> Settings:
    return Settings(database_url=DB_URL, watchdog_wait_seconds=1, control_worker_wait_seconds=1)


def _manual_jobs(manual: SqsMessageQueue) -> list[ManualControlJob]:
    messages = manual.dequeue(10, 1)
    manual.complete([message.handle for message in messages])
    return [ControlJob.from_json(message.body) for message in messages]


@pytest.mark.asyncio
async def test_a_command_left_pending_goes_back_on_the_manual_queue_once(engine, queues) -> None:
    check, manual, _ = queues
    unsent = _record(engine, seconds_ago=90)
    _record(engine, seconds_ago=30, cmd_id=2)
    _record(engine, seconds_ago=90, source=CommandSource.AUTO, cmd_id=3)
    consumer = build(_settings(), watchdog_check=check, manual_command=manual)

    await SqsJobQueue(watchdog_check=check).enqueue(WatchdogJob(at=datetime.now(UTC)))
    await consumer.run_once()

    assert _manual_jobs(manual) == [ManualControlJob(command_id=unsent)]
    # 점검을 끝낸 통은 큐에서 지웠다.
    assert check.dequeue(10, 0) == []


@pytest.mark.asyncio
async def test_a_watchdog_job_reaches_the_hub_through_the_control_worker(engine, queues) -> None:
    host = os.environ.get("TEMPIO_TEST_MQTT_HOST", "")
    if not host:
        reason = "TEMPIO_TEST_MQTT_HOST 가 없어 와치독 끝까지 테스트를 건너뛴다"
        if os.environ.get("TEMPIO_REQUIRE_MQTT") == "1":
            raise RuntimeError(f"TEMPIO_REQUIRE_MQTT=1 — {reason}")
        pytest.skip(reason)
    port = int(os.environ.get("TEMPIO_TEST_MQTT_PORT", "1883"))
    check, manual, auto = queues
    unsent = _record(engine, seconds_ago=90, cmd_id=11)
    settings = _settings()
    watchdog = build(settings, watchdog_check=check, manual_command=manual)
    publisher = MqttPublisher(host, port)
    control_worker = build_control_worker(
        settings, manual_command=manual, auto_command=auto, publisher=publisher
    )

    await SqsJobQueue(watchdog_check=check).enqueue(WatchdogJob(at=datetime.now(UTC)))
    await watchdog.run_once()

    topic = MQTT_TOPIC_COMMANDS_TEMPLATE.format(hub_id=MacAddress(value=HUB_MAC).compact)
    async with aiomqtt.Client(host, port) as listener:
        await listener.subscribe(topic, qos=1)
        await publisher.connect()
        try:
            await control_worker.run_once()
            message = await asyncio.wait_for(anext(aiter(listener.messages)), timeout=5)
        finally:
            await publisher.disconnect()

    [sent] = json.loads(message.payload)["commands"]
    assert (sent["target"], sent["cmd_id"]) == (IR_NODE_MAC, 11)
    with engine.connect() as conn:
        status = conn.execute(
            text("select status from device_commands where id = :id"), {"id": str(unsent)}
        ).scalar_one()
    assert status == "SENT"
