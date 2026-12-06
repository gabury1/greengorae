"""`ReportBatchForwarder` — 받은 보고를 모아 `ReportBatch` 여러 통으로 큐에 넣고, 전부 들어간 뒤에만 token 을 돌려준다."""

import logging
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from app.core.ports.contracts.queue_message import ReportBatch, ReportItem
from app.core.ports.external.message_queue import MessageQueue

logger = logging.getLogger(__name__)

# `{"v":1,"items":[]}` — 항목 없는 통의 바이트. 항목 바이트에 이것과 쉼표를 더하면 통의 크기다.
_ENVELOPE_BYTES = len(ReportBatch(items=[]).to_json().encode("utf-8"))
_SEPARATOR_BYTES = len(",")

# SQS 는 본문에 이 둘이 있으면 그 통을 영구 거부한다(ElasticMQ 실측 `InvalidAttributeValue` ·
# `SenderFault=True`). JSON 은 제어문자(<0x20)는 이스케이프하지만 이 둘은 그대로 둔다.
_POISON_CHARACTERS = ("￾", "￿")


class FlushFailed(RuntimeError):
    """재시도를 다 썼는데도 큐에 넣지 못한 통이 남았다. 그 통의 항목은 이미 버퍼에서 빠졌다."""


@dataclass(frozen=True)
class _Buffered:
    item: ReportItem
    token: int
    size: int  # 항목 하나의 JSON 바이트(utf-8)


class ReportBatchForwarder:
    """받은 보고를 버퍼에 모았다가 `ReportBatch` 여러 통으로 큐에 넣는다.

    MQTT 를 모른다. token 은 구독기가 PUBACK 에 쓸 정수(paho 의 mid)일 뿐이다. 큐에 들어가지 못한
    항목의 token 은 돌려주지 않는다 — ACK 가 안 나가면 브로커가 다시 주므로, 여기서는 버퍼를 비우기만
    한다. `add` 는 paho 루프 스레드가, `due` · `flush` · `discard` 는 메인 스레드가 부른다 — 버퍼는
    락 하나로 감싼다.

    Args:
        queue: 묶음을 넣을 큐.
        max_items: 이만큼 모이면 보낼 때다.
        max_bytes: 한 통의 JSON 바이트 상한. 버퍼가 이만큼 모여도 보낼 때다.
        max_wait_seconds: 첫 항목이 들어온 뒤 이만큼 지나면 보낼 때다.
        retry_delays: 넣지 못한 통을 다시 넣기 전에 쉬는 초. 길이가 재시도 횟수다.
        monotonic: 단조 시계.
        sleep: 재시도 사이에 쉬는 함수.
        log_flushes: 성공한 flush 마다 `receiver_batch_flushed` 한 줄을 남긴다.
    """

    def __init__(
        self,
        queue: MessageQueue,
        *,
        max_items: int = 200,
        max_bytes: int = 200_000,
        max_wait_seconds: float = 0.5,
        retry_delays: Sequence[float] = (0.2, 0.5, 1.0),
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        log_flushes: bool = True,
    ) -> None:
        self.queue = queue
        self.max_items = max_items
        self.max_bytes = max_bytes
        self.max_wait_seconds = max_wait_seconds
        self.retry_delays = tuple(retry_delays)
        self.monotonic = monotonic
        self.sleep = sleep
        self.log_flushes = log_flushes
        self.lock = threading.Lock()
        self.buffer: list[_Buffered] = []
        self.buffered_bytes = 0
        self.first_added_at = 0.0  # 버퍼가 빌 때는 0, 첫 항목이 들어온 단조 시각

    def add(self, item: ReportItem, token: int) -> None:
        """항목 하나를 버퍼에 넣는다.

        Args:
            item: 받은 보고 한 건.
            token: 이 항목이 큐에 들어간 뒤 `flush` 가 돌려줄 정수.

        Raises:
            ValueError: 항목 하나만 담은 통조차 `max_bytes` 를 넘거나, `raw` · `hub_mac` 에 SQS 가
                거부하는 문자(U+FFFE · U+FFFF)가 있으면. 넣기 전에 거절하므로 버퍼는 그대로다.
        """
        for character in _POISON_CHARACTERS:
            if character in item.raw or character in item.hub_mac:
                raise ValueError(f"report item contains U+{ord(character):04X}, which SQS refuses")
        size = len(item.model_dump_json().encode("utf-8"))
        if _ENVELOPE_BYTES + size > self.max_bytes:
            raise ValueError(f"report item of {size} bytes cannot fit a batch of {self.max_bytes} bytes")
        with self.lock:
            if not self.buffer:
                self.first_added_at = self.monotonic()
            self.buffer.append(_Buffered(item=item, token=token, size=size))
            self.buffered_bytes += size

    def due(self) -> bool:
        """지금 보낼 때인가.

        Returns:
            항목 수 · 바이트 · 첫 항목 뒤 흐른 시간 중 하나라도 상한에 닿았으면 True. 빈 버퍼면 False.
        """
        with self.lock:
            if not self.buffer:
                return False
            if len(self.buffer) >= self.max_items or self.buffered_bytes >= self.max_bytes:
                return True
            return self.monotonic() - self.first_added_at >= self.max_wait_seconds

    def flush(self) -> list[int]:
        """버퍼를 비워 큐에 넣고, 전부 들어갔으면 넣은 순서대로 token 을 돌려준다.

        Returns:
            버퍼에 있던 모든 항목의 token. 빈 버퍼면 빈 목록.

        Raises:
            FlushFailed: 재시도를 다 써도 들어가지 못한 통이 있으면. token 은 하나도 돌려주지 않는다.
        """
        with self.lock:
            taken = self.buffer
            waited_ms = (self.monotonic() - self.first_added_at) * 1000 if taken else 0.0
            self.buffer = []
            self.buffered_bytes = 0
            self.first_added_at = 0.0
        if not taken:
            return []
        bodies = [batch.to_json() for batch in self._pack(taken)]
        enqueue_started = self.monotonic()
        retries = self._enqueue_with_retries(bodies)
        if self.log_flushes:
            self._log_flushed(
                items=len(taken),
                bodies=bodies,
                waited_ms=waited_ms,
                enqueue_ms=(self.monotonic() - enqueue_started) * 1000,
                retries=retries,
            )
        return [entry.token for entry in taken]

    def discard(self) -> int:
        """버퍼를 넣지 않고 비운다. ACK 하지 않을 것이므로 브로커가 다시 준다.

        Returns:
            버린 항목 수.
        """
        with self.lock:
            dropped = len(self.buffer)
            self.buffer = []
            self.buffered_bytes = 0
            self.first_added_at = 0.0
        return dropped

    def _pack(self, taken: list[_Buffered]) -> list[ReportBatch]:
        """항목을 순서대로 한 통에 담을 수 있을 만큼 담고, 넘치면 다음 통을 연다.

        통의 크기는 봉투(`_ENVELOPE_BYTES`) + 항목 바이트 + 항목 사이 쉼표다. `add` 가 항목 하나는
        반드시 한 통에 들어감을 보장했으므로 통이 비어 있으면 항목은 항상 들어간다.
        """
        batches: list[ReportBatch] = []
        current: list[ReportItem] = []
        current_bytes = _ENVELOPE_BYTES
        for entry in taken:
            added = entry.size + (_SEPARATOR_BYTES if current else 0)
            if current and current_bytes + added > self.max_bytes:
                batches.append(ReportBatch(items=current))
                current = []
                current_bytes = _ENVELOPE_BYTES
                added = entry.size
            current.append(entry.item)
            current_bytes += added
        batches.append(ReportBatch(items=current))
        return batches

    def _log_flushed(
        self, *, items: int, bodies: list[str], waited_ms: float, enqueue_ms: float, retries: int
    ) -> None:
        """성공한 flush 한 번의 처리량 줄. 숫자는 숫자 필드로 두어 LogQL unwrap 으로 합계 · 분위수를 뽑는다."""
        logger.info(
            "report batch flushed",
            extra={
                "_obs": {
                    "event": "receiver_batch_flushed",
                    "log_group": "system",
                    "payload": {
                        "items": items,
                        "queue_messages": len(bodies),
                        "bytes": sum(len(body.encode("utf-8")) for body in bodies),
                        "buffer_wait_ms": round(waited_ms, 1),
                        "enqueue_ms": round(enqueue_ms, 1),
                        "retries": retries,
                    },
                }
            },
        )

    def _enqueue_with_retries(self, bodies: list[str]) -> int:
        """통을 넣고 쓴 재시도 횟수를 돌려준다."""
        pending = bodies
        for attempt, delay in enumerate((0.0, *self.retry_delays)):  # 첫 시도 + 재시도
            if delay:
                logger.warning(
                    "report batch enqueue retry %d/%d after %.1fs", attempt, len(self.retry_delays), delay
                )
                self.sleep(delay)
            try:
                failed = self.queue.enqueue(pending)
            except Exception:
                # 큐에 닿지 못하면 이 호출의 본문 전부가 실패한 것이다 — 부분 실패와 같은 길로 보내
                # 재시도를 쓰고, 끝내 못 넣으면 `FlushFailed` 하나로 부른 쪽에 알린다.
                logger.exception(
                    "report batch enqueue raised; treating all %d bodies as failed", len(pending)
                )
                failed = list(range(len(pending)))
            if not failed:
                return attempt
            pending = [pending[index] for index in failed]
        raise FlushFailed(
            f"{len(pending)} report batch bodies not enqueued after {len(self.retry_delays)} retries"
        )
