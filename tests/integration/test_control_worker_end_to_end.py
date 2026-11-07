"""제어 워커를 진입점 조립 그대로 띄워, 명령이 큐 → DB → 브로커로 나가는지 잰다.

- DB 에 PENDING 명령 행을 넣고 수동 명령 큐에 그 id 를, 자동 명령 큐에 id 묶음을 넣는다
- 한 바퀴 돌면 허브 토픽으로 명령이 나가고, 행이 SENT 가 되고, 큐가 빈다

접속은 `TEMPIO_TEST_DATABASE_URL` · `TEMPIO_TEST_SQS_ENDPOINT_URL` · `TEMPIO_TEST_MQTT_HOST`.
SQS · MQTT 가 없으면 skip, `TEMPIO_REQUIRE_SQS=1` · `TEMPIO_REQUIRE_MQTT=1` 이면 실패한다.
DB 쪽 가드는 `tests/integration/conftest.py` 에 있다. 큐는 테스트가 만들고 지운다.
"""

from __future__ import annotations

import asyncio
import json
import os
from datetime import datetime, timezone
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
from app.core.domain.models.device.enums import CommandSource, CommandStatus, CommandType
from app.core.domain.models.device.values.mac_address import MacAddress
from app.core.ports.contracts.control_job import ManualControlJob, ScheduledControlJob
from app.entrypoints.control_worker.build import build
from tests.integration.conftest import DB_URL, make_integration_engine, purge_devices, seed_devices

HUB_MAC = "9E:1F:00:00:07:01"
NODE_MAC = "9E:1F:00:00:07:02"
HUB_ID = UUID("019701ce-0000-7000-8000-000000000701")
NODE_ID = UUID("019701ce-0000-7000-8000-000000000702")


def _required(env: str, require: str, what: str) -> str:
    value = os.environ.get(env, "")
    if value:
        return value
    reason = f"{env} 가 없어 {what} 를 건너뛴다"
    if os.environ.get(require) == "1":
        raise RuntimeError(f"{require}=1 — {reason}")
    pytest.skip(reason)


@pytest.fixture()
def engine():
    engine = make_integration_engine(
        DB_URL, required_tables={"device_commands": "20261103_0001_command_numbers"}
    )
    _cleanup(engine)
    with engine.begin() as conn:
        seed_devices(conn, (HUB_MAC, "HUB"), (NODE_MAC, "SENSOR_NODE"))
        conn.execute(
            text(
                "insert into hubs (id, name, mac_address, firmware_version) values (:id, :mac, :mac, 'unknown')"
            ),
            {"id": str(HUB_ID), "mac": HUB_MAC},
        )
        conn.execute(
            text(
                "insert into nodes (id, hub_id, mac_address, node_type, firmware_version) "
                "values (:id, :hub, :mac, 'SENSOR_NODE', 'unknown')"
            ),
            {"id": str(NODE_ID), "hub": str(HUB_ID), "mac": NODE_MAC},
        )
    yield engine
    _cleanup(engine)
    engine.dispose()


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("delete from device_commands where hub_id = :hub"), {"hub": str(HUB_ID)})
        conn.execute(text("delete from nodes where mac_address = :mac"), {"mac": NODE_MAC})
        conn.execute(text("delete from hubs where mac_address = :mac"), {"mac": HUB_MAC})
        purge_devices(conn, NODE_MAC, HUB_MAC)


@pytest.fixture()
def queues():
    endpoint = _required("TEMPIO_TEST_SQS_ENDPOINT_URL", "TEMPIO_REQUIRE_SQS", "제어 워커 끝까지 테스트")
    client = make_sqs_client(endpoint_url=endpoint, region="elasticmq", read_timeout_seconds=10)
    urls = [
        client.create_queue(
            QueueName=f"control-e2e-{name}-{uuid4().hex[:8]}", Attributes={"VisibilityTimeout": "5"}
        )["QueueUrl"]
        for name in ("manual", "auto")
    ]
    try:
        yield tuple(SqsMessageQueue(client=client, queue_url=url) for url in urls)
    finally:
        for url in urls:
            client.delete_queue(QueueUrl=url)


@pytest.mark.asyncio
async def test_a_manual_job_is_published_to_the_hub_and_marked_sent(engine, queues) -> None:
    host = _required("TEMPIO_TEST_MQTT_HOST", "TEMPIO_REQUIRE_MQTT", "제어 워커 끝까지 테스트")
    port = int(os.environ.get("TEMPIO_TEST_MQTT_PORT", "1883"))
    manual, auto = queues
    commands = PostgresDeviceCommandRepository(sessionmaker(engine), command_ttl_seconds=180)
    row = commands.create(
        DeviceCommand.issue(
            command_type=CommandType.TEST,
            payload={"led": True},
            source=CommandSource.SYSTEM,
            now=datetime.now(timezone.utc),
            node_id=NODE_ID,
            hub_id=HUB_ID,
            cmd_id=321,
        )
    )
    await SqsJobQueue(manual_command=manual, auto_command=auto).enqueue(ManualControlJob(command_id=row.id))

    publisher = MqttPublisher(host, port)
    consumer = build(
        Settings(database_url=DB_URL, control_worker_wait_seconds=1),
        manual_command=manual,
        auto_command=auto,
        publisher=publisher,
    )
    topic = MQTT_TOPIC_COMMANDS_TEMPLATE.format(hub_id=MacAddress(value=HUB_MAC).compact)
    async with aiomqtt.Client(host, port) as listener:
        await listener.subscribe(topic, qos=1)
        await publisher.connect()
        try:
            await consumer.run_once()
            message = await asyncio.wait_for(anext(aiter(listener.messages)), timeout=5)
        finally:
            await publisher.disconnect()

    [sent] = json.loads(message.payload)["commands"]
    assert (sent["type"], sent["target"], sent["payload"]) == ("TEST", NODE_MAC, {"led": True})
    stored = commands.find(row.id)
    assert stored.status is CommandStatus.SENT
    # 허브로 나간 번호는 기록할 때 정한 행의 번호 그대로다.
    assert stored.cmd_id == sent["cmd_id"] == 321
    assert manual.dequeue(10, 0) == []


@pytest.mark.asyncio
async def test_a_scheduled_bundle_is_published_and_marked_sent_at_once(engine, queues) -> None:
    host = _required("TEMPIO_TEST_MQTT_HOST", "TEMPIO_REQUIRE_MQTT", "제어 워커 끝까지 테스트")
    port = int(os.environ.get("TEMPIO_TEST_MQTT_PORT", "1883"))
    manual, auto = queues
    commands = PostgresDeviceCommandRepository(sessionmaker(engine), command_ttl_seconds=180)
    now = datetime.now(timezone.utc)
    rows = [
        commands.create(
            DeviceCommand.issue(
                command_type=command_type,
                payload={},
                source=CommandSource.SYSTEM,
                now=now,
                node_id=NODE_ID,
                hub_id=HUB_ID,
                cmd_id=cmd_id,
            )
        )
        for command_type, cmd_id in ((CommandType.TEST, 401), (CommandType.SET_INTERVAL, 402))
    ]
    await SqsJobQueue(manual_command=manual, auto_command=auto).enqueue(
        ScheduledControlJob(tick_at=now, k=0, part=0, command_ids=[row.id for row in rows])
    )

    publisher = MqttPublisher(host, port)
    consumer = build(
        Settings(database_url=DB_URL, control_worker_wait_seconds=1),
        manual_command=manual,
        auto_command=auto,
        publisher=publisher,
    )
    topic = MQTT_TOPIC_COMMANDS_TEMPLATE.format(hub_id=MacAddress(value=HUB_MAC).compact)
    async with aiomqtt.Client(host, port) as listener:
        await listener.subscribe(topic, qos=1)
        await publisher.connect()
        try:
            await consumer.run_once()
            received = []
            messages = aiter(listener.messages)
            for _ in rows:
                message = await asyncio.wait_for(anext(messages), timeout=5)
                received.extend(c["cmd_id"] for c in json.loads(message.payload)["commands"])
        finally:
            await publisher.disconnect()

    assert sorted(received) == [401, 402]
    assert [commands.find(row.id).status for row in rows] == [CommandStatus.SENT, CommandStatus.SENT]
    assert auto.dequeue(10, 0) == []
