"""저장 워커 프로세스의 시동 — `python -m app.entrypoints.store_worker`.

맨 위에서 생명주기를 쥔다. consumer(`SqsReportConsumer`)는 한 바퀴(꺼내기 · 가르기 · usecase ·
지우기)만 알고, 몇 바퀴를 언제까지 도나 · 시그널에 어떻게 멈추나는 여기서 정한다.
조립은 `build.py` 가 직접 한다(앱 조립기를 거치지 않는다).
"""

import logging
import signal
import threading
from typing import Any

from app.common.bootstrap import runtime
from app.common.config import Settings
from app.core.adapters.outbound.queue.sqs_message_queue import SqsMessageQueue, make_sqs_client
from app.entrypoints.store_worker.build import build
from app.entrypoints.store_worker.consumer import SqsReportConsumer

logger = logging.getLogger(__name__)


def serve(consumer: SqsReportConsumer, stopping: threading.Event) -> None:
    """`stopping` 이 설 때까지 한 바퀴씩 돈다. 한 바퀴의 실패는 로그만 남기고 다음 바퀴로 간다.

    바퀴 중간에는 멈추지 않는다 — 시그널은 신호만 세우고, 지금 바퀴가 끝난 뒤 여기서 나간다.
    실패한 바퀴의 통은 지우지 않았으므로 visibility 가 끝나면 다시 보인다.
    """
    while not stopping.is_set():
        try:
            consumer.run_once()
        except Exception as exc:
            logger.error(
                "store batch failed: %s",
                exc,
                extra={
                    "_obs": {
                        "event": "store_batch_failed",
                        "log_group": "system",
                        "payload": {"error_type": type(exc).__name__},
                    }
                },
            )


def main() -> int:
    """보고 큐를 붙여 저장 워커를 띄운다. SIGTERM · SIGINT 를 받으면 지금 바퀴를 끝내고 나간다.

    Returns:
        정상 종료면 0, 큐 URL 이 비어 뜨지 못하면 2.
    """
    settings = Settings()
    with runtime(settings):
        if not settings.report_queue_url:
            logger.error(
                "TEMPIO_REPORT_QUEUE_URL 이 비어 있어 저장 워커를 띄우지 않는다",
                extra={
                    "_obs": {
                        "event": "store_worker_config_invalid",
                        "log_group": "system",
                        "payload": {"missing": "TEMPIO_REPORT_QUEUE_URL"},
                    }
                },
            )
            return 2

        # 읽기 상한은 long poll 대기보다 커야 한다. 같으면 빈 큐에서 기다리다 `ReadTimeoutError` 가 난다.
        client = make_sqs_client(
            endpoint_url=settings.sqs_endpoint_url,
            region=settings.aws_region,
            read_timeout_seconds=settings.store_worker_wait_seconds + 5,
        )
        consumer = build(settings, SqsMessageQueue(client=client, queue_url=settings.report_queue_url))
        stopping = threading.Event()

        def on_signal(signum: int, frame: Any) -> None:
            logger.info("store worker got signal %s, stopping after this round", signal.Signals(signum).name)
            stopping.set()

        signal.signal(signal.SIGTERM, on_signal)
        signal.signal(signal.SIGINT, on_signal)

        logger.info("store worker started")
        serve(consumer, stopping)
        logger.info("store worker stopped")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
