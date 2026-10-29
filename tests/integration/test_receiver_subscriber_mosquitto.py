"""`PahoReportSubscriber` 가 진짜 브로커(compose 의 mosquitto)와 맺는 약속.

- QoS1 보고가 `on_report` 로 오고 허브 MAC 이 canonical 이다
- ACK 없이 끊고 같은 client id 로 다시 붙으면 같은 메시지가 다시 온다(영구 세션 · 수동 ACK)
- 같은 구독기를 `stop` 했다 `start` 해도 미확인이 다시 온다 — 수신 본체가 큐 실패 뒤 쓰는 길이다
- ACK 한 것은 다시 오지 않는다
- 꺼진 동안 발행한 것을 다시 켜면 받는다 — `stop` 이 구독을 풀지 않아서다
- 같은 공유 그룹의 구독기 둘이면 한 건은 둘 중 하나만 받는다

접속은 `TEMPIO_TEST_MQTT_HOST`(로컬 compose 는 localhost). 없으면 skip, `TEMPIO_REQUIRE_MQTT=1` 이면 실패.
테스트마다 쓴 client id 의 영구 세션을 끝에 지운다 — 브로커에 남으면 `persistent_client_expiration` 까지 쌓인다.
"""

import os
import threading
import time
from uuid import uuid4

import paho.mqtt.client as mqtt
import pytest

from app.core.ports.contracts.queue_message import ReportItem
from app.entrypoints.receiver.subscriber import PahoReportSubscriber

HOST_ENV = "TEMPIO_TEST_MQTT_HOST"
PORT_ENV = "TEMPIO_TEST_MQTT_PORT"
REQUIRE_ENV = "TEMPIO_REQUIRE_MQTT"

# 「오지 않는다」를 재는 시간. 같은 브로커에서 재전달은 CONNACK 직후 수 ms 안에 온다.
QUIET_SECONDS = 1.0


def _broker() -> tuple[str, int]:
    host = os.environ.get(HOST_ENV, "")
    if host:
        return host, int(os.environ.get(PORT_ENV, "1883"))
    reason = f"{HOST_ENV} 가 없어 mosquitto 통합 테스트를 건너뛴다"
    if os.environ.get(REQUIRE_ENV) == "1":
        raise RuntimeError(f"{REQUIRE_ENV}=1 — {reason}")
    pytest.skip(reason)


class _Collected:
    """`on_report` 로 받은 것만 모은다. paho 루프 스레드가 넣고 테스트 스레드가 읽는다."""

    def __init__(self):
        self.items: list[tuple[ReportItem, int]] = []
        self.lock = threading.Lock()

    def on_report(self, item: ReportItem, mid: int) -> None:
        with self.lock:
            self.items.append((item, mid))

    def raws(self) -> list[str]:
        with self.lock:
            return sorted(item.raw for item, _ in self.items)

    def mids(self) -> list[int]:
        with self.lock:
            return [mid for _, mid in self.items]

    def clear(self) -> None:
        with self.lock:
            self.items.clear()


def _wait_until(predicate, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return predicate()


def _publish(host: str, port: int, topic: str, payloads: list[bytes]) -> None:
    publisher = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"test-pub-{uuid4().hex[:8]}")
    publisher.connect(host, port)
    publisher.loop_start()
    try:
        for payload in payloads:
            publisher.publish(topic, payload, qos=1).wait_for_publish(timeout=5)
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


class _Harness:
    """구독기를 띄우고, 테스트가 끝나면 전부 멈춘 뒤 쓴 client id 의 세션을 지운다."""

    def __init__(self, host: str, port: int):
        self.host = host
        self.port = port
        self.group = f"rx-{uuid4().hex[:8]}"
        self.subscribers: list[PahoReportSubscriber] = []
        self.client_ids: set[str] = set()

    def start(self, n: int = 1) -> tuple[PahoReportSubscriber, _Collected]:
        collected = _Collected()
        client_id = f"{self.group}-{n}"
        subscriber = PahoReportSubscriber(
            host=self.host,
            port=self.port,
            client_id=client_id,
            share_group=self.group,
            on_report=collected.on_report,
        )
        subscriber.start()
        self.subscribers.append(subscriber)
        self.client_ids.add(client_id)
        return subscriber, collected

    def close(self) -> None:
        for subscriber in self.subscribers:
            subscriber.stop()  # 먼저 멈춘다 — 살아 있으면 지운 세션을 다시 만든다
        for client_id in self.client_ids:
            _forget_session(self.host, self.port, client_id)


@pytest.fixture
def harness():
    host, port = _broker()
    opened = _Harness(host, port)
    yield opened
    opened.close()


def test_qos1_reports_arrive_through_on_report_with_canonical_mac(harness):
    subscriber, collected = harness.start()
    assert _wait_until(subscriber.is_subscribed)

    _publish(
        harness.host, harness.port, "tempio/aabbccddee01/report", [b'{"seq":1}', b'{"seq":2}', b'{"seq":3}']
    )

    assert _wait_until(lambda: len(collected.items) == 3)
    assert {item.hub_mac for item, _ in collected.items} == {"AA:BB:CC:DD:EE:01"}
    assert collected.raws() == ['{"seq":1}', '{"seq":2}', '{"seq":3}']


def test_unacked_messages_are_redelivered_after_reconnecting_with_the_same_client_id(harness):
    subscriber, first = harness.start()
    assert _wait_until(subscriber.is_subscribed)
    _publish(harness.host, harness.port, "tempio/aabbccddee02/report", [b'{"seq":1}', b'{"seq":2}'])
    assert _wait_until(lambda: len(first.items) == 2)
    subscriber.stop()  # ACK 를 한 번도 안 한 채 끊는다

    _again, second = harness.start()  # 새 구독기, 같은 client id

    assert _wait_until(lambda: len(second.items) == 2)
    assert second.raws() == ['{"seq":1}', '{"seq":2}']


def test_stopping_and_starting_the_same_subscriber_redelivers_what_was_not_acked(harness):
    subscriber, collected = harness.start()
    assert _wait_until(subscriber.is_subscribed)
    _publish(harness.host, harness.port, "tempio/aabbccddee04/report", [b'{"seq":1}', b'{"seq":2}'])
    assert _wait_until(lambda: len(collected.items) == 2)
    collected.clear()

    subscriber.stop()
    subscriber.start()

    assert _wait_until(lambda: len(collected.items) == 2)
    assert collected.raws() == ['{"seq":1}', '{"seq":2}']


def test_acked_messages_do_not_come_back(harness):
    subscriber, collected = harness.start()
    assert _wait_until(subscriber.is_subscribed)
    _publish(harness.host, harness.port, "tempio/aabbccddee05/report", [b'{"seq":1}', b'{"seq":2}'])
    assert _wait_until(lambda: len(collected.items) == 2)
    subscriber.ack(collected.mids())
    collected.clear()

    subscriber.stop()  # PUBACK 이 DISCONNECT 보다 먼저 나간다
    subscriber.start()
    assert _wait_until(subscriber.is_subscribed)
    time.sleep(QUIET_SECONDS)

    assert collected.raws() == []


def test_reports_published_while_stopped_arrive_after_starting_again(harness):
    subscriber, collected = harness.start()
    assert _wait_until(subscriber.is_subscribed)
    subscriber.stop()  # 구독을 풀지 않으므로 브로커가 이 세션 앞으로 쌓아 둔다

    _publish(harness.host, harness.port, "tempio/aabbccddee06/report", [b'{"seq":1}', b'{"seq":2}'])
    subscriber.start()

    assert _wait_until(lambda: len(collected.items) == 2)
    assert collected.raws() == ['{"seq":1}', '{"seq":2}']


def test_two_subscribers_in_one_share_group_each_get_a_message_only_once(harness):
    started = [harness.start(n) for n in (1, 2)]
    assert all(_wait_until(s.is_subscribed) for s, _ in started)

    payloads = [f'{{"seq":{i}}}'.encode() for i in range(20)]
    _publish(harness.host, harness.port, "tempio/aabbccddee03/report", payloads)

    assert _wait_until(lambda: sum(len(c.items) for _, c in started) == 20)
    seen = sorted(raw for _, c in started for raw in c.raws())
    assert seen == sorted(p.decode() for p in payloads)  # 한 건씩, 겹침 없이
