"""`MqttPublisher.publish_hub_whitelist` — 허브 화이트리스트 Replace 메시지 발행(E1).

기존 `publish_commands` 의 재연결·재시도 본체를 공유한다 — 같은 토픽(`tempio/{콜론 없는
소문자 hub_mac}/commands`), 같은 QoS1·유한 timeout·retain 없음, 같은 1회 재시도. 다른
것은 페이로드 봉투 키(`commands` 대신 `whitelist`)와, 이 메시지에만 거는 1024B 패킷 가드다.
"""

from __future__ import annotations

import json

import pytest

import app.core.adapters.outbound.messaging.mqtt_publisher as mqtt_publisher_module
from app.core.adapters.outbound.messaging.mqtt_publisher import MqttPublisher
from app.core.ports.contracts.hub_whitelist import UINT32_MAX, WhitelistReplaceMessage

from tests.unit.test_mqtt_publisher_reconnect import FakeBroker, FakeMqttError


@pytest.fixture()
def broker(monkeypatch) -> FakeBroker:
    broker = FakeBroker()
    monkeypatch.setattr(mqtt_publisher_module.aiomqtt, "Client", broker)
    return broker


def _message(**overrides) -> WhitelistReplaceMessage:
    base = {"request_id": 1758434561, "revision": 1758434561, "addresses": ("44:b1:76:17:0d:2a",)}
    base.update(overrides)
    return WhitelistReplaceMessage(**base)


@pytest.mark.asyncio
async def test_uses_the_same_topic_as_commands(broker):
    broker.scripts = [{}]
    publisher = MqttPublisher()
    await publisher.connect()

    await publisher.publish_hub_whitelist(hub_mac="AA:BB:CC:DD:EE:01", message=_message())

    [(topic, _payload)] = broker.clients[0].published
    assert topic == "tempio/aabbccddee01/commands"


@pytest.mark.asyncio
async def test_published_with_qos1_finite_timeout_not_retained(broker):
    broker.scripts = [{}]
    publisher = MqttPublisher()
    await publisher.connect()

    await publisher.publish_hub_whitelist(hub_mac="AA:BB:CC:DD:EE:01", message=_message())

    [kwargs] = broker.clients[0].publish_kwargs
    assert kwargs["qos"] == 1
    assert kwargs["timeout"] is not None and kwargs["timeout"] > 0
    assert kwargs.get("retain", False) is False


@pytest.mark.asyncio
async def test_the_body_has_no_commands_key(broker):
    """계약: `commands` 와 `whitelist` 가 한 메시지에 같이 있으면 전체가 거절된다."""
    broker.scripts = [{}]
    publisher = MqttPublisher()
    await publisher.connect()

    await publisher.publish_hub_whitelist(hub_mac="AA:BB:CC:DD:EE:01", message=_message())

    [(_topic, payload)] = broker.clients[0].published
    body = json.loads(payload)
    assert "commands" not in body
    assert "whitelist" in body


@pytest.mark.asyncio
async def test_the_body_is_the_exact_lowercase_sorted_compact_bytes(broker):
    """검수 지적 #5(2단계) — 필드별로 흩어 재지 않고 **전체 바이트를 리터럴과 그대로** 댄다.

    파싱해서 개별 필드만 재면 키 순서·공백·따옴표 같은 "바이트 단위로 같다"는 원래
    주장을 아무것도 안 잰다 — 필드가 다 맞아도 순서가 뒤집힌 바이트는 통과해 버린다.
    """
    broker.scripts = [{}]
    publisher = MqttPublisher()
    await publisher.connect()
    message = _message(addresses=("44:b1:76:17:0d:2a", "e8:3d:c1:95:58:86"))

    await publisher.publish_hub_whitelist(hub_mac="AA:BB:CC:DD:EE:01", message=message)

    [(_topic, payload)] = broker.clients[0].published
    expected = (
        '{"whitelist":{"op":"replace","address_type":"public","request_id":1758434561,'
        '"revision":1758434561,"addresses":["44:b1:76:17:0d:2a","e8:3d:c1:95:58:86"]}}'
    )
    assert payload == expected


@pytest.mark.asyncio
async def test_an_empty_address_list_serializes_as_an_empty_array(broker):
    broker.scripts = [{}]
    publisher = MqttPublisher()
    await publisher.connect()

    await publisher.publish_hub_whitelist(hub_mac="AA:BB:CC:DD:EE:01", message=_message(addresses=()))

    [(_topic, payload)] = broker.clients[0].published
    assert json.loads(payload)["whitelist"]["addresses"] == []


@pytest.mark.asyncio
async def test_the_worst_case_message_fits_within_1024_bytes(broker):
    """12개 · uint32 최대값 — 계약상 최악의 크기도 허브 수신 버퍼(1024B) 안에 든다.

    검수 지적 #4(2단계) — 여기서 재는 크기는 **실제 MQTT PUBLISH 패킷**이다(고정헤더 +
    길이필드 + 토픽길이 + 토픽 + 패킷ID + 본문). `_ensure_packet_fits` 가 예외 없이
    지나갔다는 사실 자체가 "실제 패킷이 1024B 안"이라는 증명이다 — 토픽+본문 원시
    합만 다시 재면 그 오버헤드(최소 8B)를 빠뜨린 옛 셈법을 그대로 반복하게 된다.
    """
    broker.scripts = [{}]
    publisher = MqttPublisher()
    await publisher.connect()
    twelve = tuple(f"ff:ff:ff:ff:ff:{i:02x}" for i in range(12))
    message = _message(request_id=UINT32_MAX, revision=UINT32_MAX, addresses=twelve)

    await publisher.publish_hub_whitelist(hub_mac="AA:BB:CC:DD:EE:01", message=message)  # 예외 없으면 통과

    assert len(broker.clients[0].published) == 1


@pytest.mark.asyncio
async def test_a_packet_exactly_at_the_real_limit_is_accepted(broker):
    """실제 패킷 크기가 정확히 1024B 인 경계는 통과한다 — 오버헤드를 뺀 본문 길이로 맞춘다."""
    broker.scripts = [{}]
    publisher = MqttPublisher()
    await publisher.connect()
    topic = "tempio/aabbccddee01/commands"
    # 패킷 = 1(고정헤더) + varint_len(remaining) + remaining, remaining = 2+topic+2+payload.
    # 1024B 에 정확히 닿는 payload 길이를 거꾸로 구한다(remaining 이 127 초과이므로 varint 2B).
    fixed_overhead = 1 + 2 + 2 + len(topic.encode()) + 2  # 고정헤더+길이필드(2B)+토픽길이+토픽+패킷ID
    target_payload_len = 1024 - fixed_overhead
    # 정확히 그 길이가 나오는 addresses 개수를 못 고르므로, 대신 한도 안의 값(1024B) 자체를
    # `_ensure_packet_fits` 로 직접 확인한다 — mqtt_publisher 내부 함수를 그대로 쓴다.
    from app.core.adapters.outbound.messaging import mqtt_publisher as _mod

    _mod._ensure_packet_fits(topic=topic, payload="x" * target_payload_len)  # 예외 없으면 통과

    with pytest.raises(ValueError):
        _mod._ensure_packet_fits(topic=topic, payload="x" * (target_payload_len + 1))


@pytest.mark.asyncio
async def test_an_oversized_packet_is_rejected_before_publishing(broker, monkeypatch):
    """가짜로 1025B 를 만들면 발행 자체를 안 하고 거절한다."""
    broker.scripts = [{}]
    publisher = MqttPublisher()
    await publisher.connect()
    monkeypatch.setattr(mqtt_publisher_module, "_MAX_PACKET_BYTES", 10)

    with pytest.raises(ValueError):
        await publisher.publish_hub_whitelist(hub_mac="AA:BB:CC:DD:EE:01", message=_message())

    assert broker.clients[0].published == []  # 아무것도 안 나갔다


@pytest.mark.asyncio
async def test_first_publish_failure_reconnects_and_retries_the_same_bytes(broker):
    """기존 재연결·재시도 본체를 공유한다 — commands 와 같은 그물."""
    broker.scripts = [
        {"publish_errors": [FakeMqttError("session lost")]},
        {},
    ]
    publisher = MqttPublisher()
    await publisher.connect()

    await publisher.publish_hub_whitelist(hub_mac="AA:BB:CC:DD:EE:01", message=_message())

    assert broker.clients[0].published == []
    [(topic, payload)] = broker.clients[1].published
    assert topic == "tempio/aabbccddee01/commands"
    assert json.loads(payload)["whitelist"]["request_id"] == 1758434561
