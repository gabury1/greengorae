"""`PahoReportSubscriber` — 브로커에서 받아 `ReportItem` 으로 넘기고, 시키는 mid 만 순서대로 PUBACK 한다.

paho 는 가짜 클라이언트로 바꿔 끼운다. 진짜 브로커의 약속(재전달 · 공유 구독)은 tests/integration 이 잰다.
받은 것을 언제 ACK 할지는 `tests/unit/test_receiver_main.py` 의 몫이다.
"""

from dataclasses import dataclass, field

import paho.mqtt.client as mqtt
import pytest
from paho.mqtt.reasoncodes import ReasonCode

from app.common.constants import MQTT_TOPIC_REPORT_PATTERN
from app.core.ports.contracts.queue_message import ReportItem
from app.entrypoints.receiver.subscriber import PahoReportSubscriber

_CONNACK_OK = ReasonCode(mqtt.CONNACK >> 4, identifier=0)
_SUBACK_QOS1 = ReasonCode(mqtt.SUBACK >> 4, identifier=1)
_SUBACK_FAILURE = ReasonCode(mqtt.SUBACK >> 4, identifier=0x80)


@dataclass
class _FakeMessage:
    topic: str
    payload: bytes
    mid: int
    qos: int = 1


@dataclass
class _FakePahoClient:
    client_id: str
    calls: list[tuple] = field(default_factory=list)
    on_connect: object = None
    on_message: object = None
    on_subscribe: object = None
    on_disconnect: object = None

    def subscribe(self, topic, qos=0, **_):
        self.calls.append(("subscribe", topic, qos))
        return (0, 1)

    def unsubscribe(self, topic, **_):
        self.calls.append(("unsubscribe", topic))
        return (0, 1)

    def ack(self, mid, qos):
        self.calls.append(("ack", mid, qos))
        return 0

    def reconnect_delay_set(self, min_delay=1, max_delay=120):
        self.calls.append(("reconnect_delay_set", min_delay, max_delay))

    def connect_async(self, host, port, keepalive=60, **_):
        self.calls.append(("connect_async", host, port, keepalive))

    def loop_start(self):
        self.calls.append(("loop_start",))
        return 0

    def disconnect(self, **_):
        self.calls.append(("disconnect",))
        return 0

    def loop_stop(self):
        self.calls.append(("loop_stop",))
        return 0


def _subscriber(reports: list[tuple[ReportItem, int]], clients: list[_FakePahoClient], on_report=None):
    def factory(client_id: str) -> _FakePahoClient:
        client = _FakePahoClient(client_id=client_id)
        clients.append(client)
        return client

    def collect(item: ReportItem, mid: int) -> None:
        reports.append((item, mid))

    return PahoReportSubscriber(
        host="broker",
        port=1883,
        client_id="greengorae-rx-1",
        share_group="greengorae-rx",
        on_report=on_report or collect,
        client_factory=factory,
    )


def _acks(client: _FakePahoClient) -> list[tuple]:
    return [call for call in client.calls if call[0] == "ack"]


def test_connect_subscribes_the_shared_report_topic_with_qos1():
    clients: list[_FakePahoClient] = []
    _subscriber([], clients)
    (client,) = clients

    client.on_connect(client, None, {}, _CONNACK_OK, None)

    assert ("subscribe", f"$share/greengorae-rx/{MQTT_TOPIC_REPORT_PATTERN}", 1) in client.calls
    assert client.client_id == "greengorae-rx-1"


def test_a_successful_suback_marks_subscribed_and_a_failed_one_clears_it():
    clients: list[_FakePahoClient] = []
    subscriber = _subscriber([], clients)
    (client,) = clients

    client.on_subscribe(client, None, 1, [_SUBACK_QOS1], None)
    assert subscriber.is_subscribed() is True

    client.on_subscribe(client, None, 2, [_SUBACK_FAILURE], None)
    assert subscriber.is_subscribed() is False


def test_start_hands_connecting_and_reconnecting_to_the_paho_loop_thread():
    clients: list[_FakePahoClient] = []
    subscriber = _subscriber([], clients)
    (client,) = clients

    subscriber.start()

    assert client.calls == [
        ("reconnect_delay_set", 1, 30),
        ("connect_async", "broker", 1883, 60),
        ("loop_start",),
    ]
    assert subscriber.stopping is False


def test_stop_disconnects_and_joins_the_loop_thread_without_unsubscribing():
    clients: list[_FakePahoClient] = []
    subscriber = _subscriber([], clients)
    (client,) = clients

    subscriber.stop()

    assert subscriber.stopping is True
    assert client.calls == [("disconnect",), ("loop_stop",)]  # 구독은 남긴다 — 브로커가 쌓아 두게


def test_a_report_becomes_an_item_with_the_canonical_hub_mac_and_the_raw_payload_untouched():
    clients: list[_FakePahoClient] = []
    reports: list[tuple[ReportItem, int]] = []
    _subscriber(reports, clients)
    (client,) = clients
    raw = b'{"type":"hub_status","wifi_rssi":-61}'

    client.on_message(client, None, _FakeMessage(topic="tempio/aabbccddeeff/report", payload=raw, mid=42))

    ((item, mid),) = reports
    assert item.hub_mac == "AA:BB:CC:DD:EE:FF"
    assert item.raw == '{"type":"hub_status","wifi_rssi":-61}'
    assert item.received_at.tzinfo is not None
    assert mid == 42
    assert _acks(client) == []  # 큐에 들어가기 전엔 ACK 없음


@pytest.mark.parametrize(
    "topic",
    ["tempio/report", "other/aabbccddeeff/report", "tempio/aabbccddeeff/commands", "tempio/a/b/report"],
)
def test_messages_on_topics_outside_the_pattern_are_dropped_and_acked(topic):
    clients: list[_FakePahoClient] = []
    reports: list[tuple[ReportItem, int]] = []
    _subscriber(reports, clients)
    (client,) = clients

    client.on_message(client, None, _FakeMessage(topic=topic, payload=b"{}", mid=1))

    assert reports == []
    assert _acks(client) == [("ack", 1, 1)]  # 안 하면 세션의 in-flight 한 칸을 영구히 차지한다


def test_a_topic_segment_that_is_not_a_mac_is_dropped_and_acked():
    clients: list[_FakePahoClient] = []
    reports: list[tuple[ReportItem, int]] = []
    _subscriber(reports, clients)
    (client,) = clients

    client.on_message(client, None, _FakeMessage(topic="tempio/hello/report", payload=b"{}", mid=4))

    assert reports == []
    assert _acks(client) == [("ack", 4, 1)]  # 다시 받아도 또 못 쓴다 — 버리고 ACK


def test_a_payload_that_is_not_utf8_is_dropped_and_acked():
    clients: list[_FakePahoClient] = []
    reports: list[tuple[ReportItem, int]] = []
    _subscriber(reports, clients)
    (client,) = clients

    client.on_message(client, None, _FakeMessage(topic="tempio/aabbccddeeff/report", payload=b"\xff", mid=6))

    assert reports == []
    assert _acks(client) == [("ack", 6, 1)]


def test_a_report_the_receiver_refuses_is_dropped_and_acked():
    clients: list[_FakePahoClient] = []

    def refuse(item: ReportItem, mid: int) -> None:
        raise ValueError("cannot fit a batch")

    _subscriber([], clients, on_report=refuse)
    (client,) = clients

    client.on_message(client, None, _FakeMessage(topic="tempio/aabbccddeeff/report", payload=b"{}", mid=8))

    assert _acks(client) == [("ack", 8, 1)]


def test_an_unexpected_error_is_swallowed_and_left_unacked_for_redelivery():
    clients: list[_FakePahoClient] = []

    def explode(item: ReportItem, mid: int) -> None:
        raise RuntimeError("boom")

    _subscriber([], clients, on_report=explode)
    (client,) = clients

    # 밖으로 나가면 paho 루프 스레드가 죽는다 — 여기서 예외가 올라오면 안 된다
    client.on_message(client, None, _FakeMessage(topic="tempio/aabbccddeeff/report", payload=b"{}", mid=9))

    assert _acks(client) == []


def test_ack_acks_every_mid_in_the_given_order():
    clients: list[_FakePahoClient] = []
    subscriber = _subscriber([], clients)
    (client,) = clients

    subscriber.ack([5, 6, 7])

    assert _acks(client) == [("ack", 5, 1), ("ack", 6, 1), ("ack", 7, 1)]


def test_qos0_reports_have_mid_0_and_are_never_acked():
    # mosquitto 2 는 PUBACK mid=0 을 protocol error 로 끊는다(실측). 펌웨어 보고는 지금 QoS0(D13).
    clients: list[_FakePahoClient] = []
    subscriber = _subscriber([], clients)
    (client,) = clients

    subscriber.ack([0, 7, 0, 8])

    assert _acks(client) == [("ack", 7, 1), ("ack", 8, 1)]
