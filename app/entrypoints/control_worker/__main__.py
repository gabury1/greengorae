"""제어 워커 프로세스의 시작점. `python -m app.entrypoints.control_worker` 로 띄운다.

맨 위에서 생명주기를 쥔다. consumer(`ControlJobConsumer`)는 한 바퀴(꺼내기 · 핸들러 · 지우기)만 알고,
몇 바퀴를 언제까지 도나 · 시그널에 어떻게 멈추나는 여기서 정한다. 핸들러와 발행기가 async 라
루프는 `asyncio.run` 아래에서 돈다. 조립은 `build.py` 가 직접 한다.
"""

import asyncio
import logging
import signal
import threading
from typing import Any, Protocol

from app.common.bootstrap import runtime
from app.common.config import Settings
from app.core.adapters.outbound.messaging.mqtt_publisher import MqttPublisher
from app.core.adapters.outbound.queue.sqs_message_queue import SqsMessageQueue, make_sqs_client
from app.core.ports.external.job_consumer import JobConsumer
from app.entrypoints.control_worker.build import build

logger = logging.getLogger(__name__)


class _Stopping(Protocol):
    def is_set(self) -> bool: ...


async def serve(consumer: JobConsumer, stopping: _Stopping) -> None:
    """`stopping` 이 설 때까지 한 바퀴씩 돈다. 한 바퀴의 실패는 로그만 남기고 다음 바퀴로 간다.

    바퀴 중간에는 멈추지 않는다. 시그널은 멈춤 표시만 켜고, 지금 바퀴가 끝난 뒤 여기서 나간다.
    한 바퀴는 길어야 `control_worker_wait_seconds` 다(쉬는 동안의 long poll).
    """
    while not stopping.is_set():
        try:
            await consumer.run_once()
        except Exception as exc:
            logger.error(
                "control round failed: %s",
                exc,
                extra={
                    "_obs": {
                        "event": "control_round_failed",
                        "log_group": "system",
                        "payload": {"error_type": type(exc).__name__},
                    }
                },
            )


async def run(consumer: JobConsumer, publisher: MqttPublisher, stopping: _Stopping) -> None:
    """브로커 연결을 연 채 `serve` 를 돌고, 멈추면 연결을 닫는다.

    연결은 루프 하나에 하나다. 연결이 끊기면 발행기가 발행할 때 다시 붙는다(`MqttPublisher`).
    """
    await publisher.connect()
    try:
        await serve(consumer, stopping)
    finally:
        await publisher.disconnect()


def _has_queue_urls(settings: Settings) -> bool:
    """수동 · 자동 명령 큐 URL 이 둘 다 있는가. 하나라도 비면 무엇이 빠졌는지 로그를 남기고 거짓."""
    missing = [
        name
        for name, url in (
            ("TEMPIO_MANUAL_COMMAND_QUEUE_URL", settings.manual_command_queue_url),
            ("TEMPIO_AUTO_COMMAND_QUEUE_URL", settings.auto_command_queue_url),
        )
        if not url
    ]
    if missing:
        logger.error(
            "제어 큐 URL 이 비어 있어 제어 워커를 띄우지 않는다: %s",
            ", ".join(missing),
            extra={
                "_obs": {
                    "event": "control_worker_config_invalid",
                    "log_group": "system",
                    "payload": {"missing": missing},
                }
            },
        )
    return not missing


def main() -> int:
    """수동 · 자동 제어 큐를 붙여 제어 워커를 띄운다. SIGTERM · SIGINT 를 받으면 지금 바퀴를 끝내고 나간다.

    Returns:
        정상 종료면 0, 큐 URL 이 하나라도 비어 뜨지 못하면 2.
    """
    settings = Settings()
    with runtime(settings):
        if not _has_queue_urls(settings):
            return 2

        # 읽기 상한은 long poll 대기보다 커야 한다. 같으면 빈 큐에서 기다리다 `ReadTimeoutError` 가 난다.
        client = make_sqs_client(
            endpoint_url=settings.sqs_endpoint_url,
            region=settings.aws_region,
            read_timeout_seconds=settings.control_worker_wait_seconds + 5,
        )
        publisher = MqttPublisher(settings.mqtt_broker_host, settings.mqtt_broker_port)
        consumer = build(
            settings,
            manual_command=SqsMessageQueue(client=client, queue_url=settings.manual_command_queue_url),
            auto_command=SqsMessageQueue(client=client, queue_url=settings.auto_command_queue_url),
            publisher=publisher,
        )
        # 시그널 처리기는 이벤트 루프 밖(메인 스레드)에서 불린다. 거기서 켜도 안전한 threading.Event 를 쓴다.
        stopping = threading.Event()

        def on_signal(signum: int, frame: Any) -> None:
            logger.info(
                "control worker got signal %s, stopping after this round", signal.Signals(signum).name
            )
            stopping.set()

        signal.signal(signal.SIGTERM, on_signal)
        signal.signal(signal.SIGINT, on_signal)

        logger.info("control worker started")
        asyncio.run(run(consumer, publisher, stopping))
        logger.info("control worker stopped")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
