"""컨테이너 배선 — 앱의 작업 큐를 같은 프로세스 큐와 SQS 큐 중에서 고르고, 앱 안 MQTT 를 끌 수 있는가.

기본값은 지금 운영 그대로다: 같은 프로세스 큐(명령을 앱이 바로 보낸다)와 앱 안 MQTT 구독기 · 발행기.
SQS 큐를 고르면 앱은 기록한 명령을 수동 명령 큐에 넣기만 하고, 보내는 일은 제어 워커가 한다.
앱 안 MQTT 를 끄면 보고는 수신 워커가 받는다. DB 없이 돈다(`verify_ready` 를 no-op 으로 막는다).
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.common.config import Settings
from app.common.container import build_app_container
from app.core.adapters.inbound.mqtt_subscriber import MqttSubscriber
from app.core.adapters.outbound.messaging.mqtt_publisher import MqttPublisher
from app.core.adapters.outbound.persistence.postgres_schema_readiness import PostgresSchemaReadiness
from app.core.adapters.outbound.queue.in_process_job_queue import InProcessJobQueue
from app.core.adapters.outbound.queue.sqs_job_queue import SqsJobQueue
from app.core.ports.contracts.queue_job import QueueName

MANUAL_URL = "http://elasticmq:9324/000000000000/stage3-manual"
TRIGGER_URL = "http://elasticmq:9324/000000000000/stage3-schedule-trigger"
WATCHDOG_URL = "http://elasticmq:9324/000000000000/stage3-watchdog-check"


@pytest.fixture(autouse=True)
def _no_db(monkeypatch):
    monkeypatch.setattr(PostgresSchemaReadiness, "verify_ready", lambda self: None)


def _settings(**overrides) -> Settings:
    return Settings(
        database_url="postgresql+psycopg://u:p@localhost:5432/db",
        invite_code_hash_secret="test-invite-secret",
        jwt_secret_key="test-jwt-secret",
        sqs_endpoint_url="http://elasticmq:9324",
        **overrides,
    )


def _manual_command_queue(container):
    return container.manual_control_usecase.command_dispatch_service.job_queue


def test_defaults_keep_the_in_process_queue_and_the_in_app_mqtt() -> None:
    settings = Settings()
    assert settings.app_job_queue == "in_process"
    assert settings.app_mqtt_enabled is True

    container = build_app_container(_settings())

    assert isinstance(_manual_command_queue(container), InProcessJobQueue)
    assert isinstance(container.publisher, MqttPublisher)
    assert isinstance(container.subscriber, MqttSubscriber)
    assert container.schedule_job_router is not None
    assert container.watchdog_job_router is not None


def test_unknown_job_queue_value_is_refused() -> None:
    with pytest.raises(ValidationError):
        _settings(app_job_queue="kafka")


def test_sqs_without_in_app_mqtt_puts_manual_commands_on_the_manual_queue() -> None:
    container = build_app_container(
        _settings(
            app_job_queue="sqs",
            app_mqtt_enabled=False,
            embedded_tick_scheduler=False,
            manual_command_queue_url=MANUAL_URL,
        )
    )

    queue = _manual_command_queue(container)
    assert isinstance(queue, SqsJobQueue)
    assert queue.queues[QueueName.MANUAL_COMMAND].queue_url == MANUAL_URL
    assert queue.queues[QueueName.MANUAL_COMMAND].client.meta.endpoint_url == "http://elasticmq:9324"
    # 앱 틱이 꺼져 있으면 신호 · 점검 큐를 쥐지 않는다. 앱이 넣을 일이 없다.
    assert queue.queues[QueueName.SCHEDULE_TRIGGER] is None
    assert queue.queues[QueueName.WATCHDOG_CHECK] is None
    # 자동 명령 · 버킷은 스케줄러가 넣는다. 앱은 넣지 않는다.
    assert queue.queues[QueueName.AUTO_COMMAND] is None
    assert queue.queues[QueueName.SCHEDULE_BUCKET] is None
    # 화이트리스트도 같은 수동 명령 큐로 간다.
    assert container.sync_hub_whitelist_usecase is not None
    assert container.publisher is None
    assert container.subscriber is None
    # 스케줄 · 와치독 작업은 워커가 처리한다. 앱 안에서 처리하는 라우터는 없다.
    assert container.schedule_job_router is None
    assert container.watchdog_job_router is None


def test_sqs_with_in_app_ticks_feeds_the_trigger_and_watchdog_queues() -> None:
    container = build_app_container(
        _settings(
            app_job_queue="sqs",
            app_mqtt_enabled=False,
            embedded_tick_scheduler=True,
            manual_command_queue_url=MANUAL_URL,
            schedule_trigger_queue_url=TRIGGER_URL,
            watchdog_check_queue_url=WATCHDOG_URL,
        )
    )

    queue = container.zone_schedule_tick.job_queue
    assert queue is _manual_command_queue(container)
    assert container.watchdog_tick.job_queue is queue
    assert queue.queues[QueueName.SCHEDULE_TRIGGER].queue_url == TRIGGER_URL
    assert queue.queues[QueueName.WATCHDOG_CHECK].queue_url == WATCHDOG_URL


def test_sqs_keeps_the_in_app_mqtt_when_it_is_left_on() -> None:
    container = build_app_container(
        _settings(
            app_job_queue="sqs",
            embedded_tick_scheduler=False,
            manual_command_queue_url=MANUAL_URL,
        )
    )

    assert isinstance(_manual_command_queue(container), SqsJobQueue)
    assert isinstance(container.publisher, MqttPublisher)
    assert isinstance(container.subscriber, MqttSubscriber)
    assert container.subscriber._ack_callback is not None


def test_sqs_refuses_to_build_without_the_manual_queue_url() -> None:
    with pytest.raises(ValueError, match="TEMPIO_MANUAL_COMMAND_QUEUE_URL"):
        build_app_container(
            _settings(app_job_queue="sqs", app_mqtt_enabled=False, embedded_tick_scheduler=False)
        )


@pytest.mark.parametrize(
    ("missing", "urls"),
    [
        ("TEMPIO_SCHEDULE_TRIGGER_QUEUE_URL", {"watchdog_check_queue_url": WATCHDOG_URL}),
        ("TEMPIO_WATCHDOG_CHECK_QUEUE_URL", {"schedule_trigger_queue_url": TRIGGER_URL}),
    ],
)
def test_sqs_with_in_app_ticks_refuses_to_build_without_their_queue_urls(missing, urls) -> None:
    with pytest.raises(ValueError, match=missing):
        build_app_container(
            _settings(
                app_job_queue="sqs",
                app_mqtt_enabled=False,
                embedded_tick_scheduler=True,
                manual_command_queue_url=MANUAL_URL,
                **urls,
            )
        )


def test_in_process_queue_without_in_app_mqtt_is_refused() -> None:
    # 같은 프로세스 큐는 명령을 앱이 직접 보낸다. 발행기가 없으면 명령이 나갈 길이 없다.
    with pytest.raises(ValueError, match="TEMPIO_APP_MQTT_ENABLED"):
        build_app_container(_settings(app_mqtt_enabled=False))
