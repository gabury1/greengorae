"""수신 프로세스의 시동 — `python -m app.entrypoints.receiver`."""

import logging
import random
import signal
import threading
from typing import Any

from app.common.bootstrap import runtime
from app.common.config import Settings
from app.entrypoints.receiver.build import build
from app.entrypoints.receiver.forwarder import FlushFailed, ReportBatchForwarder
from app.entrypoints.receiver.subscriber import PahoReportSubscriber

logger = logging.getLogger(__name__)

_RESTART_JITTER = 0.2  # 재시작 백오프에 ±20%


def flush_and_ack(subscriber: PahoReportSubscriber, forwarder: ReportBatchForwarder) -> bool:
    """때가 됐으면 전송기를 비우고, 큐에 들어간 token 을 그 순서대로 ACK 한다.

    Args:
        subscriber: ACK 를 보낼 구독기.
        forwarder: 받은 보고를 모아 둔 전송기.

    Returns:
        비우고 ACK 했으면 True, 아직 때가 아니면 False.

    Raises:
        FlushFailed: 큐에 끝내 못 넣었으면. ACK 는 하나도 나가지 않았다.
    """
    if not forwarder.due():
        return False
    subscriber.ack(forwarder.flush())
    return True


def run(
    subscriber: PahoReportSubscriber,
    forwarder: ReportBatchForwarder,
    stop: threading.Event,
    *,
    flush_interval_seconds: float = 0.1,
    restart_max_seconds: float = 30.0,
) -> None:
    """붙고 · 받고 · 묶어 넣고 · ACK 하는 수신 프로세스의 본체. `stop` 이 설 때까지 돈다.

    받기는 구독기의 paho 루프 스레드가 하고, flush · ACK 는 전부 이 스레드 한 곳에서 한다.
    구독기는 MQTT 만 알고 전송기는 큐만 안다 — 받은 것을 큐에 넣은 뒤에만 ACK 하는 순서는 여기서
    정한다.

    큐에 끝내 못 넣으면(`FlushFailed`) 구독기를 멈추고, 버퍼에 남은 뒷 항목도 버린 뒤 다시 붙는다.
    ACK 를 하나도 안 했으므로 브로커가 미확인 메시지를 다시 준다. 뒷 항목을 남겨 두면 앞 묶음은
    미확인인데 뒤를 먼저 ACK 하게 된다. 버리기 전에 멈추는 것은 그 사이에 루프 스레드가 새 항목을
    넣지 못하게 하기 위해서다. 연달아 실패하면 다시 붙기 전에 1 · 2 · 4 … 초(상한
    `restart_max_seconds`, ±20%)를 `stop.wait` 로 쉰다 — 시그널이 오면 바로 깬다. 실패 횟수는
    flush 가 성공해야 0 으로 돌아간다.

    `stop` 이 서면 남은 것을 때와 상관없이 마지막으로 넣어 ACK 하고 구독기를 멈춘다. 구독은 풀지
    않는다 — 영구 세션의 구독이 남아야 꺼진 동안 온 보고를 브로커가 쌓아 둔다. 마지막 flush 가
    실패하면 그냥 둔다 — ACK 가 안 나갔으니 브로커가 다시 준다.

    Args:
        subscriber: 받을 구독기. 이 함수가 `start` 하고 `stop` 한다.
        forwarder: 받은 것을 큐에 넣을 전송기. `subscriber` 의 `on_report` 가 이것의 `add` 여야 한다.
        stop: 서면 끝낸다. 시그널 핸들러가 세운다.
        flush_interval_seconds: `forwarder.due` 를 재는 간격.
        restart_max_seconds: 연달은 실패 뒤 다시 붙기 전 쉬는 시간의 상한.
    """
    subscriber.start()
    failures = 0
    while not stop.wait(flush_interval_seconds):
        try:
            flushed = flush_and_ack(subscriber, forwarder)
        except FlushFailed:
            failures += 1
            logger.exception("report flush failed (%d in a row); restarting without ack", failures)
            subscriber.stop()
            logger.warning("discarded %d buffered reports for redelivery", forwarder.discard())
            if failures > 1:
                # 지수를 묶어 둔다 — 몇 시간 이어진 장애에서 2 ** 실패 횟수가 float 를 넘지 않게.
                base = min(restart_max_seconds, 2.0 ** min(failures - 2, 16))
                delay = base * random.uniform(1 - _RESTART_JITTER, 1 + _RESTART_JITTER)
                logger.warning("mqtt restarting in %.1fs", delay)
                if stop.wait(delay):
                    break
            subscriber.start()
            continue
        if flushed:
            failures = 0

    try:
        subscriber.ack(forwarder.flush())
    except FlushFailed:
        logger.exception("final report flush failed; leaving messages unacked for redelivery")
    subscriber.stop()


def main() -> int:
    settings = Settings()
    stop = threading.Event()
    with runtime(settings):
        subscriber, forwarder = build(settings)

        def on_signal(signum: int, frame: Any) -> None:
            # 표시만 한다 — 락 · 네트워크 · sleep 을 시그널 핸들러에서 하면 메인 스레드와 엉킨다.
            logger.info("receiver got signal %s, stopping", signal.Signals(signum).name)
            stop.set()

        signal.signal(signal.SIGTERM, on_signal)
        signal.signal(signal.SIGINT, on_signal)
        run(subscriber, forwarder, stop)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
