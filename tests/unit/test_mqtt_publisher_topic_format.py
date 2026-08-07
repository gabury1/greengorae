"""MqttPublisher 발행 토픽 형식 — CommandEnvelope.hub_id(canonical MAC)가 실제
publish_commands() 호출에서 펌웨어 토픽 형식(tempio/<콜론없는 소문자>/commands)으로
변환되는지 검증한다.

test_mac_normalization.py의 예전 TestMqttPublisherTopicFormat은 canonical_mac/topic_hub_id
순수 함수만 조합해 기대 문자열을 계산했을 뿐 MqttPublisher를 세우지 않았다 — publisher
안에서 topic_hub_id 호출을 지워도 그 테스트는 통과했다. 여기서는 aiomqtt.Client를
대역으로 바꿔치기하고, 실제 publish_commands()가 대역에 넘긴 topic 인자를 읽는다.
"""

from __future__ import annotations

import pytest

import app.core.adapters.outbound.messaging.mqtt_publisher as mqtt_publisher_module
from app.core.adapters.outbound.messaging.mqtt_publisher import MqttPublisher
from app.core.ports.contracts.command import Command, CommandEnvelope


class _FakeClient:
    """aiomqtt.Client 대역 — publish() 인자만 기록한다. 연결/해제는 그냥 통과시킨다."""

    def __init__(self):
        self.published: list[tuple[str, str]] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return None

    async def publish(self, topic, payload, **kwargs):
        self.published.append((topic, payload))


@pytest.fixture()
def fake_client(monkeypatch) -> _FakeClient:
    client = _FakeClient()
    monkeypatch.setattr(mqtt_publisher_module.aiomqtt, "Client", lambda host, port: client)
    return client


def _envelope(hub_id: str) -> CommandEnvelope:
    return CommandEnvelope(
        hub_id=hub_id,
        commands=[
            Command(
                cmd_id=1,
                target="AA:BB:CC:DD:EE:02",
                type="IR_SEND",
                payload={"power": True},
            )
        ],
    )


class TestMqttPublisherTopicFormat:
    """CommandEnvelope.hub_id가 canonical MAC일 때 발행 토픽이
    tempio/{topic_hub_id}/commands 형식이 되는지, 실제 발행 경로에서 확인한다.
    """

    @pytest.mark.asyncio
    async def test_publish_topic_uses_firmware_format(self, fake_client):
        """canonical MAC 'AA:BB:CC:DD:EE:01' → 토픽 'tempio/aabbccddee01/commands'."""
        publisher = MqttPublisher()
        await publisher.connect()

        await publisher.publish_commands(_envelope("AA:BB:CC:DD:EE:01"))

        [(topic, _payload)] = fake_client.published
        assert topic == "tempio/aabbccddee01/commands"
