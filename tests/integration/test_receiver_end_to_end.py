"""수신 프로세스를 진입점의 조립 그대로 띄워, 브로커(mosquitto)에서 받은 보고가 큐(ElasticMQ)에 들어가는지 잰다.

- 진짜 `build(settings)` 가 조립한 구독기 · 전송기를 `__main__.run` 이 돌린다
- QoS1 보고 3건이 `ReportBatch` 로 큐에 들어가고, 허브 MAC 은 canonical · `raw` 는 보낸 원문 그대로다
- 큐에 들어간 것은 ACK 됐다 — 멈춘 뒤 같은 client id 로 다시 붙어도 다시 오지 않는다

접속은 `TEMPIO_TEST_MQTT_HOST` · `TEMPIO_TEST_SQS_ENDPOINT_URL`(로컬 compose 는 localhost ·
http://localhost:9324). 하나라도 없으면 skip, `TEMPIO_REQUIRE_MQTT=1` · `TEMPIO_REQUIRE_SQS=1` 이면 실패.
큐는 테스트가 만들고 지우며, 쓴 client id 의 영구 세션도 끝에 지운다.
"""

import os
import threading
import time
from uuid import uuid4

import paho.mqtt.client as mqtt
import pytest

from app.common.config import Settings
from app.core.adapters.outbound.queue.sqs_message_queue import SqsMessageQueue, make_sqs_client
from app.core.ports.contracts.queue_message import ReportBatch, ReportItem
from app.entrypoints.receiver.__main__ import run
from app.entrypoints.receiver.build import build
from app.entrypoints.receiver.subscriber import PahoReportSubscriber

MQTT_HOST_ENV = "TEMPIO_TEST_MQTT_HOST"
MQTT_PORT_ENV = "TEMPIO_TEST_MQTT_PORT"
MQTT_REQUIRE_ENV = "TEMPIO_REQUIRE_MQTT"
SQS_ENDPOINT_ENV = "TEMPIO_TEST_SQS_ENDPOINT_URL"
SQS_REQUIRE_ENV = "TEMPIO_REQUIRE_SQS"

WAIT_SECONDS = 10.0
# 「오지 않는다」를 재는 시간. 같은 브로커에서 재전달은 CONNACK 직후 수 ms 안에 온다.
QUIET_SECONDS = 1.0

TOPIC = "tempio/aabbccddee10/report"
PAYLOADS = ['{"seq":1,"t":21.5}', '{"seq":2,"t":21.6}', '{"seq":3,"t":21.7}']


def _broker() -> tuple[str, int]:
    host = os.environ.get(MQTT_HOST_ENV, "")
    if host:
        return host, int(os.environ.get(MQTT_PORT_ENV, "1883"))
    reason = f"{MQTT_HOST_ENV} 가 없어 수신 끝-끝 테스트를 건너뛴다"
    if os.environ.get(MQTT_REQUIRE_ENV) == "1":
        raise RuntimeError(f"{MQTT_REQUIRE_ENV}=1 — {reason}")
    pytest.skip(reason)


def _sqs_endpoint_url() -> str:
    url = os.environ.get(SQS_ENDPOINT_ENV, "")
    if url:
        return url
    reason = f"{SQS_ENDPOINT_ENV} 가 없어 수신 끝-끝 테스트를 건너뛴다"
    if os.environ.get(SQS_REQUIRE_ENV) == "1":
        raise RuntimeError(f"{SQS_REQUIRE_ENV}=1 — {reason}")
    pytest.skip(reason)


def _wait_until(predicate, timeout: float = WAIT_SECONDS) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return predicate()


def _publish(host: str, port: int, topic: str, payloads: list[str], qos: int = 1) -> None:
    publisher = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"test-pub-{uuid4().hex[:8]}")
    publisher.connect(host, port)
    publisher.loop_start()
    try:
        for payload in payloads:
            publisher.publish(topic, payload.encode("utf-8"), qos=qos).wait_for_publish(timeout=5)
    finally:
        publisher.disconnect()
        publisher.loop_stop()


def _forget_session(host: str, port: int, client_id: str) -> None:
    # 같은 id 로 clean_session=True 접속하면 브로커가 그 영구 세션(구독 · 쌓인 메시지)을 지운다.
    connected = threading.Event()
    cleaner = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id, clean_session=True)
    cleaner.on_connect = lambda client, userdata, flags, reason_code, properties: connected.set()
    cleaner.connect(host, port)
    cleaner.loop_start()
    try:
        assert connected.wait(5), f"session cleanup for {client_id} did not connect"
    finally:
        cleaner.disconnect()
        cleaner.loop_stop()


def _drain(queue: SqsMessageQueue, want_items: int) -> list[ReportItem]:
    """큐에서 꺼낸 `ReportBatch` 의 항목을 `want_items` 개가 될 때까지(최대 `WAIT_SECONDS`) 모은다."""
    items: list[ReportItem] = []
    deadline = time.monotonic() + WAIT_SECONDS
    while len(items) < want_items and time.monotonic() < deadline:
        messages = queue.dequeue(max_messages=10, wait_seconds=1)
        for message in messages:
            items.extend(ReportBatch.from_json(message.body).items)
        queue.complete([message.handle for message in messages])
    return items


@pytest.fixture
def report_queue():
    client = make_sqs_client(endpoint_url=_sqs_endpoint_url(), region="elasticmq")
    queue_url = client.create_queue(QueueName=f"e2e-{uuid4().hex[:12]}")["QueueUrl"]
    try:
        yield SqsMessageQueue(client=client, queue_url=queue_url)
    finally:
        client.delete_queue(QueueUrl=queue_url)


def test_reports_published_to_the_broker_land_in_the_queue_and_are_acked(report_queue):
    host, port = _broker()
    group = f"rx-{uuid4().hex[:8]}"
    client_id = f"{group}-1"
    settings = Settings(
        _env_file=None,
        mqtt_broker_host=host,
        mqtt_broker_port=port,
        sqs_endpoint_url=_sqs_endpoint_url(),
        report_queue_url=report_queue.queue_url,
        aws_region="elasticmq",
        receiver_client_id=client_id,
        receiver_share_group=group,
    )
    subscriber, forwarder = build(settings)
    stop = threading.Event()
    worker = threading.Thread(target=run, args=(subscriber, forwarder, stop), daemon=True)
    worker.start()
    try:
        assert _wait_until(subscriber.is_subscribed), "receiver did not subscribe"
        _publish(host, port, TOPIC, PAYLOADS)

        items = _drain(report_queue, len(PAYLOADS))

        assert len(items) == 3
        assert {item.hub_mac for item in items} == {"AA:BB:CC:DD:EE:10"}
        assert sorted(item.raw for item in items) == sorted(PAYLOADS)
    finally:
        stop.set()
        worker.join(WAIT_SECONDS)
    assert not worker.is_alive(), "receiver loop did not stop"

    redelivered: list[ReportItem] = []
    again = PahoReportSubscriber(
        host=host,
        port=port,
        client_id=client_id,
        share_group=group,
        on_report=lambda item, mid: redelivered.append(item),
    )
    again.start()
    try:
        assert _wait_until(again.is_subscribed)
        time.sleep(QUIET_SECONDS)
        assert redelivered == []
    finally:
        again.stop()
        _forget_session(host, port, client_id)


def test_qos0_and_qos1_reports_together_do_not_get_the_receiver_kicked(report_queue):
    # 지금 펌웨어 · 가상 허브는 보고를 QoS0 으로 보낸다(D13). QoS0 의 mid 0 에 PUBACK 을 보내면
    # mosquitto 가 protocol error 로 끊고, 다시 붙는 사이 QoS1 보고가 두 번 들어갔다(실측).
    host, port = _broker()
    group = f"rx-{uuid4().hex[:8]}"
    client_id = f"{group}-1"
    settings = Settings(
        _env_file=None,
        mqtt_broker_host=host,
        mqtt_broker_port=port,
        sqs_endpoint_url=_sqs_endpoint_url(),
        report_queue_url=report_queue.queue_url,
        aws_region="elasticmq",
        receiver_client_id=client_id,
        receiver_share_group=group,
    )
    subscriber, forwarder = build(settings)
    disconnects: list[object] = []
    original = subscriber.client.on_disconnect

    def record_disconnect(*args):
        disconnects.append(args)
        return original(*args)

    subscriber.client.on_disconnect = record_disconnect
    stop = threading.Event()
    worker = threading.Thread(target=run, args=(subscriber, forwarder, stop), daemon=True)
    worker.start()
    qos0 = ['{"seq":10}', '{"seq":11}', '{"seq":12}']
    qos1 = ['{"seq":13}', '{"seq":14}', '{"seq":15}']
    try:
        assert _wait_until(subscriber.is_subscribed), "receiver did not subscribe"
        _publish(host, port, TOPIC, qos0, qos=0)
        time.sleep(1.0)  # QoS0 묶음이 flush · ACK 될 시간
        _publish(host, port, TOPIC, qos1, qos=1)

        items = _drain(report_queue, len(qos0) + len(qos1))
        time.sleep(QUIET_SECONDS)
        leftovers = report_queue.dequeue(max_messages=10, wait_seconds=1)
        items += [item for m in leftovers for item in ReportBatch.from_json(m.body).items]

        assert sorted(item.raw for item in items) == sorted(qos0 + qos1)  # 중복 없음
        assert disconnects == []  # 쫓겨나지 않았다
    finally:
        stop.set()
        worker.join(WAIT_SECONDS)
        _forget_session(host, port, client_id)
