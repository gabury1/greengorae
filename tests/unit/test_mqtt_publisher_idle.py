"""MqttPublisher — 오래 쉰 연결은 쓰기 전에 버리고 새로 붙는다.

람다는 호출 사이에 실행 환경을 얼린다. 그동안 이벤트 루프가 안 돌아 킵얼라이브 핑이 나가지 않고,
브로커는 킵얼라이브 × 1.5 동안 소식이 없는 연결을 닫는다. 깨어난 실행 환경이 그 연결에 그대로
발행하면 PUBACK 을 발행 시간 초과까지 기다린 뒤에야 다시 붙는다. 그래서 마지막으로 연결을 쓴 뒤
킵얼라이브보다 오래 지났으면, 확인하지 않고 바로 새 연결로 보낸다.
"""

from __future__ import annotations

import pytest

import app.core.adapters.outbound.messaging.mqtt_publisher as mqtt_publisher_module
from app.core.adapters.outbound.messaging.mqtt_publisher import MqttPublisher
from tests.unit.test_mqtt_publisher_reconnect import FakeBroker, _envelope


class FakeClock:
    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture()
def clock(monkeypatch) -> FakeClock:
    clock = FakeClock()
    monkeypatch.setattr(mqtt_publisher_module, "_elapsed_clock", clock)
    return clock


@pytest.fixture()
def broker(monkeypatch) -> FakeBroker:
    broker = FakeBroker()
    monkeypatch.setattr(mqtt_publisher_module.aiomqtt, "Client", broker)
    return broker


IDLE = mqtt_publisher_module._IDLE_RECONNECT_S


@pytest.mark.asyncio
async def test_idle_longer_than_limit_reconnects_before_publish(broker, clock):
    """마지막 사용 뒤 상한보다 오래 쉬었으면 옛 연결에는 쓰지 않고 새 연결로 보낸다."""
    publisher = MqttPublisher()
    await publisher.publish_commands(_envelope())

    clock.now += IDLE + 1
    await publisher.publish_commands(_envelope())

    assert len(broker.clients) == 2
    assert broker.clients[0].exited is True
    assert len(broker.clients[0].published) == 1
    assert len(broker.clients[1].published) == 1


@pytest.mark.asyncio
async def test_idle_within_limit_reuses_connection(broker, clock):
    """상한 안이면 같은 연결을 그대로 쓴다."""
    publisher = MqttPublisher()
    await publisher.publish_commands(_envelope())

    clock.now += IDLE - 1
    await publisher.publish_commands(_envelope())

    assert len(broker.clients) == 1
    assert len(broker.clients[0].published) == 2


@pytest.mark.asyncio
async def test_each_publish_refreshes_last_use(broker, clock):
    """발행에 성공할 때마다 마지막 사용 시각을 새로 적는다 — 쉬지 않고 쓰는 연결은 끊지 않는다."""
    publisher = MqttPublisher()
    for _ in range(4):
        await publisher.publish_commands(_envelope())
        clock.now += IDLE * 0.75

    assert len(broker.clients) == 1
    assert len(broker.clients[0].published) == 4


@pytest.mark.asyncio
async def test_connect_counts_as_use(broker, clock):
    """막 붙은 연결은 새것이다 — connect 직후 첫 발행은 다시 붙지 않는다."""
    publisher = MqttPublisher()
    await publisher.connect()

    clock.now += IDLE - 1
    await publisher.publish_commands(_envelope())

    assert len(broker.clients) == 1


@pytest.mark.asyncio
async def test_idle_limit_is_below_broker_cutoff():
    """상한은 킵얼라이브(aiomqtt 기본 60초)를 넘지 않는다. 브로커는 그 1.5배에서 끊는다."""
    assert 0 < IDLE <= 60
