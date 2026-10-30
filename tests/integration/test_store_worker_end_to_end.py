"""저장 워커를 진입점의 조립 그대로 띄워, 큐(ElasticMQ)의 보고가 DB(Postgres)에 저장되는지 잰다.

- 통 하나(보고 둘 · hub_status · ACK)를 넣고 한 바퀴 → 리딩 두 행 · 허브 `last_seen_at` · 큐가 빈다
- 같은 통이 다시 와도 리딩은 두 행 그대로다(멱등 키)
- usecase 가 실패하면 통을 지우지 않는다. visibility 가 끝나면 다시 보인다
- 봉투를 못 읽는 통도 지우지 않는다. 받은 횟수가 차면 큐가 DLQ 로 옮긴다

접속은 `TEMPIO_TEST_DATABASE_URL` · `TEMPIO_TEST_SQS_ENDPOINT_URL`. SQS 가 없으면 skip,
`TEMPIO_REQUIRE_SQS=1` 이면 실패한다. DB 쪽 가드는 `tests/integration/conftest.py` 에 있다.
큐는 테스트가 만들고 지운다.
"""

from __future__ import annotations

import json
import os
import time
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import text

from app.common.config import Settings
from app.core.adapters.outbound.queue.sqs_message_queue import SqsMessageQueue, make_sqs_client
from app.core.ports.contracts.queue_message import ReportBatch, ReportItem
from app.entrypoints.store_worker.build import build
from tests.integration.conftest import DB_URL, make_integration_engine, purge_devices, seed_devices

SQS_ENDPOINT_ENV = "TEMPIO_TEST_SQS_ENDPOINT_URL"
SQS_REQUIRE_ENV = "TEMPIO_REQUIRE_SQS"
VISIBILITY_SECONDS = 1
# DLQ 로 옮기기까지 받는 횟수. 운영 설정(elasticmq.conf)은 10 이지만 테스트는 짧게 잰다.
MAX_RECEIVE_COUNT = 2

HUB_MAC = "9E:1F:00:00:06:01"
SENSOR_MAC = "9E:1F:00:00:06:02"


def _sqs_endpoint_url() -> str:
    url = os.environ.get(SQS_ENDPOINT_ENV, "")
    if url:
        return url
    reason = f"{SQS_ENDPOINT_ENV} 가 없어 저장 워커 끝-끝 테스트를 건너뛴다"
    if os.environ.get(SQS_REQUIRE_ENV) == "1":
        raise RuntimeError(f"{SQS_REQUIRE_ENV}=1 — {reason}")
    pytest.skip(reason)


@pytest.fixture()
def client():
    return make_sqs_client(endpoint_url=_sqs_endpoint_url(), region="elasticmq")


@pytest.fixture()
def engine():
    engine = make_integration_engine(DB_URL, required_tables={"sensor_readings": "", "devices": ""})
    _cleanup(engine)
    with engine.begin() as conn:
        seed_devices(conn, (HUB_MAC, "HUB"), (SENSOR_MAC, "SENSOR_NODE"))
    yield engine
    _cleanup(engine)
    engine.dispose()


@pytest.fixture()
def queue(client):
    queue_url = _create_queue(client, f"store-e2e-{uuid4().hex[:12]}")
    try:
        yield SqsMessageQueue(client=client, queue_url=queue_url)
    finally:
        client.delete_queue(QueueUrl=queue_url)


@pytest.fixture()
def queue_with_dlq(client):
    """`MAX_RECEIVE_COUNT` 번 받은 통을 DLQ 로 옮기는 보고 큐와 그 DLQ."""
    name = f"store-e2e-{uuid4().hex[:12]}"
    dlq_url = _create_queue(client, f"{name}-dlq")
    dlq_arn = client.get_queue_attributes(QueueUrl=dlq_url, AttributeNames=["QueueArn"])["Attributes"][
        "QueueArn"
    ]
    redrive = json.dumps({"deadLetterTargetArn": dlq_arn, "maxReceiveCount": str(MAX_RECEIVE_COUNT)})
    queue_url = _create_queue(client, name, redrive_policy=redrive)
    try:
        yield (
            SqsMessageQueue(client=client, queue_url=queue_url),
            SqsMessageQueue(client=client, queue_url=dlq_url),
        )
    finally:
        client.delete_queue(QueueUrl=queue_url)
        client.delete_queue(QueueUrl=dlq_url)


def _create_queue(client, name: str, redrive_policy: str = "") -> str:
    attributes = {"VisibilityTimeout": str(VISIBILITY_SECONDS)}
    if redrive_policy:
        attributes["RedrivePolicy"] = redrive_policy
    return client.create_queue(QueueName=name, Attributes=attributes)["QueueUrl"]


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "delete from sensor_readings where node_id in (select id from nodes where mac_address = :mac)"
            ),
            {"mac": SENSOR_MAC},
        )
        conn.execute(text("delete from nodes where mac_address = :mac"), {"mac": SENSOR_MAC})
        conn.execute(text("delete from hubs where mac_address = :mac"), {"mac": HUB_MAC})
        purge_devices(conn, HUB_MAC, SENSOR_MAC)


def _consumer(queue: SqsMessageQueue):
    return build(Settings(database_url=DB_URL, store_worker_wait_seconds=1), queue)


def _batch_body() -> str:
    """보고 둘 · hub_status 하나 · 모르는 명령의 ACK 하나를 담은 통."""
    received_at = datetime.now(UTC)
    report = json.dumps(
        {"node_id": SENSOR_MAC.lower(), "node_type": "sensor", "temperature": 24.5, "humidity": 40.0}
    )
    items = [
        ReportItem(hub_mac=HUB_MAC, received_at=received_at, raw=report),
        ReportItem(hub_mac=HUB_MAC, received_at=received_at + timedelta(seconds=1), raw=report),
        ReportItem(hub_mac=HUB_MAC, received_at=received_at, raw=json.dumps({"type": "hub_status"})),
        ReportItem(
            hub_mac=HUB_MAC,
            received_at=received_at,
            raw=json.dumps({"type": "cmd_ack", "cmd_id": 404, "success": True}),
        ),
    ]
    return ReportBatch(items=items).to_json()


def _readings(engine) -> int:
    with engine.connect() as conn:
        return conn.execute(
            text(
                "select count(*) from sensor_readings"
                " where node_id = (select id from nodes where mac_address = :mac)"
            ),
            {"mac": SENSOR_MAC},
        ).scalar_one()


def _wait_for_visibility() -> None:
    time.sleep(VISIBILITY_SECONDS + 0.3)


def test_a_batch_is_stored_once_even_when_the_queue_delivers_it_again(engine, queue):
    body = _batch_body()
    consumer = _consumer(queue)

    queue.enqueue([body])
    consumer.run_once()

    with engine.connect() as conn:
        hub_seen = conn.execute(
            text("select last_seen_at from hubs where mac_address = :mac"), {"mac": HUB_MAC}
        ).scalar_one()
    assert _readings(engine) == 2
    assert hub_seen is not None
    _wait_for_visibility()
    assert queue.dequeue(10, 0) == []

    queue.enqueue([body])
    consumer.run_once()

    assert _readings(engine) == 2
    _wait_for_visibility()
    assert queue.dequeue(10, 0) == []


def test_a_batch_stays_in_the_queue_when_the_usecase_fails(engine, queue, monkeypatch):
    consumer = _consumer(queue)

    def fail(batch):
        raise RuntimeError("저장 전에 실패")

    monkeypatch.setattr(consumer.usecase, "execute", fail)
    queue.enqueue([_batch_body()])

    with pytest.raises(RuntimeError):
        consumer.run_once()

    _wait_for_visibility()
    messages = queue.dequeue(10, 0)
    assert [message.received_count for message in messages] == [2]
    assert _readings(engine) == 0


def test_an_unreadable_batch_moves_to_the_dlq_after_the_receive_limit(engine, queue_with_dlq):
    queue, dlq = queue_with_dlq
    consumer = _consumer(queue)
    queue.enqueue(["not a report batch"])

    for _ in range(MAX_RECEIVE_COUNT):
        consumer.run_once()
        _wait_for_visibility()

    assert queue.dequeue(10, 0) == []
    assert [message.body for message in dlq.dequeue(10, 0)] == ["not a report batch"]
