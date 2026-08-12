"""BE10 — MqttPublisher 발행 실패 시 재연결 + 1회 재시도.

브로커 재시작 등으로 기존 세션이 죽으면 publish가 실패한다. 이때 기존
클라이언트를 폐기(__aexit__, 예외 무시)하고 새로 connect한 뒤 1회만
재시도한다. 재시도/재연결도 실패하면 예외를 전파해 기존 FAILED 경로
(manual_control_usecase 등)를 보존한다.

미연결(_client None) 상태도 즉시 실패 대신 재연결 시도로 흡수하되,
재연결까지 실패하면 기존 의미(MQTT_NOT_CONNECTED, 503)를 유지한다.
"""

from __future__ import annotations

import pytest

import app.core.adapters.outbound.messaging.mqtt_publisher as mqtt_publisher_module
from app.common.error import AppException, InfraErrorCode
from app.core.adapters.outbound.messaging.mqtt_publisher import MqttPublisher
from app.core.ports.contracts.command import Command, CommandEnvelope


class FakeMqttError(Exception):
    pass


class FakeClient:
    def __init__(self, publish_errors=None, enter_error=None):
        self.publish_errors = list(publish_errors or [])
        self.enter_error = enter_error
        self.entered = False
        self.exited = False
        self.published: list[tuple[str, str]] = []
        self.publish_kwargs: list[dict] = []

    async def __aenter__(self):
        if self.enter_error is not None:
            raise self.enter_error
        self.entered = True
        return self

    async def __aexit__(self, exc_type, exc, tb):
        self.exited = True

    async def publish(self, topic, payload, **kwargs):
        if self.publish_errors:
            raise self.publish_errors.pop(0)
        self.published.append((topic, payload))
        self.publish_kwargs.append(kwargs)


class FakeBroker:
    """aiomqtt.Client 생성 호출을 순서대로 미리 정의된 FakeClient로 응답한다."""

    def __init__(self):
        self.scripts: list[dict] = []
        self.clients: list[FakeClient] = []

    def __call__(self, host, port):
        behavior = self.scripts.pop(0) if self.scripts else {}
        client = FakeClient(**behavior)
        self.clients.append(client)
        return client


@pytest.fixture()
def broker(monkeypatch) -> FakeBroker:
    broker = FakeBroker()
    monkeypatch.setattr(mqtt_publisher_module.aiomqtt, "Client", broker)
    return broker


def _envelope() -> CommandEnvelope:
    return CommandEnvelope(
        hub_id="AA:BB:CC:DD:EE:01",
        commands=[
            Command(
                cmd_id=1,
                target="AA:BB:CC:DD:EE:02",
                type="IR_SEND",
                payload={"power": "ON"},
            )
        ],
    )


@pytest.mark.asyncio
async def test_publish_failure_reconnects_and_retries_once(broker):
    """ⓐ 첫 publish 실패 → 기존 클라이언트 폐기 + 재연결 후 재시도 성공."""
    broker.scripts = [
        {"publish_errors": [FakeMqttError("session lost")]},
        {},
    ]
    publisher = MqttPublisher()
    await publisher.connect()

    await publisher.publish_commands(_envelope())

    assert len(broker.clients) == 2
    assert broker.clients[0].exited is True  # 기존 클라이언트 폐기
    assert broker.clients[0].published == []
    [(topic, _payload)] = broker.clients[1].published
    assert topic == "tempio/aabbccddee01/commands"


@pytest.mark.asyncio
async def test_retry_failure_propagates_exception(broker):
    """ⓑ 재시도 publish도 실패 → 예외 전파 (기존 FAILED 경로 보존)."""
    broker.scripts = [
        {"publish_errors": [FakeMqttError("first")]},
        {"publish_errors": [FakeMqttError("retry also failed")]},
    ]
    publisher = MqttPublisher()
    await publisher.connect()

    with pytest.raises(FakeMqttError, match="retry also failed"):
        await publisher.publish_commands(_envelope())


@pytest.mark.asyncio
async def test_reconnect_failure_propagates_exception(broker):
    """ⓒ 재연결 자체가 실패 → 예외 전파, 재시도는 일어나지 않는다."""
    broker.scripts = [
        {"publish_errors": [FakeMqttError("first")]},
        {"enter_error": ConnectionRefusedError("broker down")},
    ]
    publisher = MqttPublisher()
    await publisher.connect()

    with pytest.raises(ConnectionRefusedError):
        await publisher.publish_commands(_envelope())

    assert broker.clients[1].published == []


@pytest.mark.asyncio
async def test_not_connected_state_is_absorbed_by_reconnect(broker):
    """미연결 상태(_client None)도 즉시 실패 대신 재연결 시도로 흡수한다."""
    broker.scripts = [{}]
    publisher = MqttPublisher()  # connect() 호출 없음

    await publisher.publish_commands(_envelope())

    [(topic, _payload)] = broker.clients[0].published
    assert topic == "tempio/aabbccddee01/commands"


@pytest.mark.asyncio
async def test_not_connected_and_reconnect_failure_keeps_503_semantics(broker):
    """미연결 + 재연결 실패 → 기존 MQTT_NOT_CONNECTED(503) 의미 유지."""
    broker.scripts = [{"enter_error": ConnectionRefusedError("broker down")}]
    publisher = MqttPublisher()

    with pytest.raises(AppException) as exc_info:
        await publisher.publish_commands(_envelope())

    assert exc_info.value.error_code == InfraErrorCode.MQTT_NOT_CONNECTED


@pytest.mark.asyncio
async def test_commands_published_with_qos1_finite_timeout_not_retained(broker):
    """TG-209 Part B: 명령은 QoS1 + 유한 timeout으로 발행, retain은 하지 않는다.

    허브 durable session이 offline 중에도 브로커 큐에 담아 재전달하려면 서버가
    QoS1로 내야 한다. retain=True면 신규 구독자마다 마지막 명령이 재실행되므로 금지.
    """
    broker.scripts = [{}]
    publisher = MqttPublisher()
    await publisher.connect()

    await publisher.publish_commands(_envelope())

    [kwargs] = broker.clients[0].publish_kwargs
    assert kwargs["qos"] == 1
    assert kwargs["timeout"] is not None and kwargs["timeout"] > 0
    assert kwargs.get("retain", False) is False
