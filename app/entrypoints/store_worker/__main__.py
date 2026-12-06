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
from app.common.tracing import setup_tracing
from app.core.adapters.outbound.queue.sqs_message_queue import SqsMessageQueue, make_sqs_client
from app.entrypoints.store_worker.build import build
from app.entrypoints.store_worker.consumer import DatabaseUnavailable, SqsReportConsumer

logger = logging.getLogger(__name__)


def serve(consumer: SqsReportConsumer, stopping: threading.Event, *, retry_max_seconds: int) -> None:
    """`stopping` 이 설 때까지 한 바퀴씩 돈다. 한 바퀴의 실패는 로그만 남기고 다음 바퀴로 간다.

    바퀴 중간에는 멈추지 않는다 — 시그널은 신호만 세우고, 지금 바퀴가 끝난 뒤 여기서 나간다.
    실패한 바퀴의 통은 지우지 않았으므로 visibility 가 끝나면 다시 보인다.

    DB 가 멈췄으면(`DatabaseUnavailable`) 바퀴를 돌지 않고 돌아올 때까지 기다린다(W3) —
    꺼내 봐야 넣을 데가 없다. 기다리는 동안에도 시그널에 바로 깬다.
    """
    while not stopping.is_set():
        try:
            consumer.run_once()
        except DatabaseUnavailable as exc:
            _wait_for_database(consumer, stopping, exc, retry_max_seconds=retry_max_seconds)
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


def _wait_for_database(
    consumer: SqsReportConsumer,
    stopping: threading.Event,
    exc: DatabaseUnavailable,
    *,
    retry_max_seconds: int,
) -> None:
    """DB 가 돌아올 때까지 1초부터 두 배씩(최대 `retry_max_seconds`) 늘려 가며 확인한다.

    알림은 멈춤이 시작될 때 ERROR 한 번, 돌아올 때 INFO 한 번이다. 확인할 때마다 찍으면
    Slack 이 30초마다 울린다.
    """
    cause = exc.__cause__ or exc
    logger.error(
        "store worker database unavailable, pausing dequeue: %s",
        cause,
        extra={
            "_obs": {
                "event": "store_worker_db_unavailable",
                "log_group": "system",
                "payload": {"error_type": type(cause).__name__},
            }
        },
    )
    delay = 1
    waited = 0
    while not stopping.wait(delay):
        waited += delay
        if consumer.database_ready():
            logger.info(
                "store worker database is back after %ds",
                waited,
                extra={
                    "_obs": {
                        "event": "store_worker_db_recovered",
                        "log_group": "system",
                        "payload": {"waited_seconds": waited},
                    }
                },
            )
            return
        delay = min(delay * 2, retry_max_seconds)


def main() -> int:
    """보고 큐를 붙여 저장 워커를 띄운다. SIGTERM · SIGINT 를 받으면 지금 바퀴를 끝내고 나간다.

    Returns:
        정상 종료면 0, 큐 URL 이 비어 뜨지 못하면 2.
    """
    settings = Settings()
    with runtime(settings):
        # 엔진은 조립기가 만들 때 붙이므로 조립보다 먼저 켠다. 꺼져 있으면 None.
        tracing = setup_tracing(settings)
        try:
            return _run(settings)
        finally:
            if tracing is not None:
                tracing.shutdown()


def _run(settings: Settings) -> int:
    """큐를 붙여 조립하고 멈춤 신호가 설 때까지 돈다. 큐 URL 이 비면 2."""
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
    serve(consumer, stopping, retry_max_seconds=settings.store_worker_db_retry_max_seconds)
    logger.info("store worker stopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
