"""스케줄러 워커 프로세스의 시동 — `python -m app.entrypoints.scheduler`.

맨 위에서 생명주기를 쥔다. consumer(`ScheduleJobConsumer`)는 한 바퀴(꺼내기 · 핸들러 · 지우기)만 알고,
몇 바퀴를 언제까지 도나 · 시그널에 어떻게 멈추나는 여기서 정한다. 핸들러가 async 라 루프는
`asyncio.run` 아래에서 돈다. 조립은 `build.py` 가 직접 한다.
"""

import asyncio
import logging
import signal
import threading
from typing import Any, Protocol

from app.common.bootstrap import runtime
from app.common.config import Settings
from app.core.adapters.outbound.queue.sqs_message_queue import SqsMessageQueue, make_sqs_client
from app.core.ports.external.job_consumer import JobConsumer
from app.entrypoints.scheduler.build import build

logger = logging.getLogger(__name__)


class _Stopping(Protocol):
    def is_set(self) -> bool: ...


async def serve(consumer: JobConsumer, stopping: _Stopping) -> None:
    """`stopping` 이 설 때까지 한 바퀴씩 돈다. 한 바퀴의 실패는 로그만 남기고 다음 바퀴로 간다.

    바퀴 중간에는 멈추지 않는다. 시그널은 멈춤 표시만 세우고, 지금 바퀴가 끝난 뒤 여기서 나간다.
    한 바퀴는 길어야 `scheduler_wait_seconds` 다(쉬는 동안의 long poll).
    """
    while not stopping.is_set():
        try:
            await consumer.run_once()
        except Exception as exc:
            logger.error(
                "schedule round failed: %s",
                exc,
                extra={
                    "_obs": {
                        "event": "schedule_round_failed",
                        "log_group": "system",
                        "payload": {"error_type": type(exc).__name__},
                    }
                },
            )


def main() -> int:
    """계산 시작 신호 큐 · 버킷 큐 · 자동 명령 큐를 붙여 스케줄러를 띄운다. SIGTERM · SIGINT 를 받으면 지금 바퀴를 끝내고 나간다.

    Returns:
        정상 종료면 0, 큐 URL 이 하나라도 비어 뜨지 못하면 2.
    """
    settings = Settings()
    with runtime(settings):
        missing = [
            name
            for name, url in (
                ("TEMPIO_SCHEDULE_TRIGGER_QUEUE_URL", settings.schedule_trigger_queue_url),
                ("TEMPIO_SCHEDULE_BUCKET_QUEUE_URL", settings.schedule_bucket_queue_url),
                ("TEMPIO_AUTO_COMMAND_QUEUE_URL", settings.auto_command_queue_url),
            )
            if not url
        ]
        if missing:
            logger.error(
                "큐 URL 이 비어 있어 스케줄러를 띄우지 않는다: %s",
                ", ".join(missing),
                extra={
                    "_obs": {
                        "event": "scheduler_config_invalid",
                        "log_group": "system",
                        "payload": {"missing": missing},
                    }
                },
            )
            return 2

        # 읽기 상한은 long poll 대기보다 커야 한다. 같으면 빈 큐에서 기다리다 `ReadTimeoutError` 가 난다.
        client = make_sqs_client(
            endpoint_url=settings.sqs_endpoint_url,
            region=settings.aws_region,
            read_timeout_seconds=settings.scheduler_wait_seconds + 5,
        )
        consumer = build(
            settings,
            schedule_trigger=SqsMessageQueue(client=client, queue_url=settings.schedule_trigger_queue_url),
            schedule_bucket=SqsMessageQueue(client=client, queue_url=settings.schedule_bucket_queue_url),
            auto_command=SqsMessageQueue(client=client, queue_url=settings.auto_command_queue_url),
        )
        # 시그널 처리기는 메인 스레드에서 돈다. 루프 밖에서 세워도 안전하게 threading 쪽을 쓴다.
        stopping = threading.Event()

        def on_signal(signum: int, frame: Any) -> None:
            logger.info("scheduler got signal %s, stopping after this round", signal.Signals(signum).name)
            stopping.set()

        signal.signal(signal.SIGTERM, on_signal)
        signal.signal(signal.SIGINT, on_signal)

        logger.info("scheduler started")
        asyncio.run(serve(consumer, stopping))
        logger.info("scheduler stopped")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
