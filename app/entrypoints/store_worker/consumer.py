"""저장 워커 · 큐 consumer — 보고 큐에서 꺼내 원문을 가르고, usecase 가 끝난 뒤에만 지운다.

HTTP 라우터와 같은 자리(밖에서 안으로 부르는 쪽)다. 큐를 다루는 일은 여기, 원문을 가르는 일은
`report_parser.py`, 차례는 usecase 가 진다.
"""

import logging
import time
from typing import Callable

from sqlalchemy.exc import DataError, IntegrityError, InterfaceError, OperationalError

from app.common.tracing import span
from app.core.ports.contracts.queue_message import QueueMessage, ReportBatch, ReportItem
from app.core.ports.external.message_queue import MessageQueue
from app.entrypoints.store_worker.report_parser import ReportParser
from app.entrypoints.store_worker.store_report_batch_usecase import IngestBatch, StoreReportBatchUsecase

logger = logging.getLogger(__name__)

# DB 가 멈췄거나 연결이 끊겼다 — 보고 잘못이 아니라 다시 넣어도 같다. 통을 지우지 않고 기다린다.
_UNAVAILABLE = (OperationalError, InterfaceError)
# 묶음 안 어떤 한 행이 잘못됐다 — 어느 행인지는 DB 가 알려 주지 않는다. 한 건씩 다시 넣어 그 행만 뺀다.
_BAD_ROW = (IntegrityError, DataError)


class DatabaseUnavailable(Exception):
    """DB 가 멈춰 이 바퀴의 통을 하나도 안 지웠다. 기다리는 일은 부르는 쪽(`__main__.serve`)이 한다."""


class SqsReportConsumer:
    def __init__(
        self,
        queue: MessageQueue,
        usecase: StoreReportBatchUsecase,
        *,
        receive_max: int,
        wait_seconds: int,
        probe: Callable[[], None],
        log_batches: bool = True,
    ):
        self.queue = queue
        self.usecase = usecase
        self.receive_max = receive_max
        self.wait_seconds = wait_seconds
        # DB 에 `SELECT 1` 을 한 번 친다. 멈춰 있으면 예외를 낸다. 조립기가 엔진으로 만든다.
        self.probe = probe
        self.parser = ReportParser()
        # 성공한 바퀴마다 `store_batch_stored` 한 줄을 남긴다.
        self.log_batches = log_batches

    def run_once(self) -> None:
        """한 바퀴 — 꺼내기 → 가르기 → usecase → 지우기.

        1. 최대 `receive_max` 통을 꺼낸다. 비었으면 끝
        2. 통마다 봉투(`ReportBatch`)를 연다. 못 열면(모르는 `v` · 깨진 JSON) 그 통은 지우지
           않는다 — 수신 쪽 버그라 지우면 잃고, 남겨 두면 받은 횟수가 차서 DLQ 로 간다
        3. 모은 원문을 파서가 종류별로 갈라 묶음 하나로 만든다. 원문이 깨진 것은 파서가 로그 뒤
           버린다 — 다시 받아도 깨져 있으니 통은 지운다
        4. usecase 에 묶음 하나로 넘긴다. 실패하면 갈래가 셋이다(W3)
           - DB 가 멈췄다(`OperationalError` · `InterfaceError`): 아무것도 안 지우고
             `DatabaseUnavailable` 을 올린다
           - 어떤 한 행이 잘못됐다(`IntegrityError` · `DataError`): 한 건씩 다시 넣어 그 행만
             빼고 `store_batch_row_rejected` 를 남긴다
           - 그 밖: 아무것도 안 지우고 그대로 올린다(C1)
        5. 봉투를 연 통을 지운다

        Raises:
            DatabaseUnavailable: DB 가 멈춰 이 바퀴의 통을 하나도 안 지웠다.
        """
        # 1
        messages = self.queue.dequeue(self.receive_max, self.wait_seconds)
        if not messages:
            return
        # 빈 바퀴는 트레이스로 남기지 않는다. 일이 있는 바퀴 하나가 트레이스 하나다.
        with span("store_worker.batch", {"tempio.store.messages": len(messages)}, count_queries=True):
            self._store(messages)

    def _store(self, messages: list[QueueMessage]) -> None:
        """꺼낸 통을 가르고 넣고 지운다 — `run_once` 의 2 ~ 5."""
        # 2 · 3
        handles: list[str] = []
        items: list[ReportItem] = []
        for message in messages:
            try:
                envelope = ReportBatch.from_json(message.body)
            except ValueError as exc:
                logger.error(
                    "report batch envelope unreadable: %s",
                    exc,
                    extra={
                        "_obs": {
                            "event": "report_batch_invalid",
                            "log_group": "system",
                            "payload": {
                                "received_count": message.received_count,
                                "error_type": type(exc).__name__,
                            },
                        }
                    },
                )
                continue
            handles.append(message.handle)
            items.extend(envelope.items)
        if not handles:
            return
        batch = self.parser.parse(items)

        # 4 · 5
        stored_at = time.perf_counter()
        try:
            self.usecase.execute(batch)
        except _UNAVAILABLE as exc:
            raise DatabaseUnavailable from exc
        except _BAD_ROW as exc:
            self._store_one_by_one(batch, exc)
        store_ms = (time.perf_counter() - stored_at) * 1000
        completed_at = time.perf_counter()
        self.queue.complete(handles)
        if self.log_batches:
            self._log_stored(messages, batch, store_ms, (time.perf_counter() - completed_at) * 1000)

    def _log_stored(
        self, messages: list[QueueMessage], batch: IngestBatch, store_ms: float, complete_ms: float
    ) -> None:
        """성공한 바퀴 한 번의 처리량 줄. 숫자는 숫자 필드로 두어 LogQL unwrap 으로 합계 · 분위수를 뽑는다."""
        payload = {
            "queue_messages": len(messages),
            "reports": len(batch.reports),
            "hub_statuses": len(batch.hub_statuses),
            "acks": len(batch.acks),
            "store_ms": round(store_ms, 1),
            "complete_ms": round(complete_ms, 1),
        }
        sent = [m.sent_at_ms for m in messages if m.sent_at_ms is not None]
        if sent:
            payload["oldest_age_ms"] = max(0, int(time.time() * 1000) - min(sent))
        logger.info(
            "store batch stored",
            extra={"_obs": {"event": "store_batch_stored", "log_group": "system", "payload": payload}},
        )

    def database_ready(self) -> bool:
        """DB 가 다시 받는가 — `probe` 가 멈춤 오류를 내면 아니다."""
        try:
            self.probe()
        except _UNAVAILABLE:
            return False
        return True

    def _store_one_by_one(self, batch: IngestBatch, first_error: Exception) -> None:
        """묶음을 한 건씩 다시 넣어 잘못된 행만 뺀다. 데이터 오류 때만 타는 드문 길이다."""
        dropped = 0
        for single in _singles(batch):
            try:
                self.usecase.execute(single)
            except _UNAVAILABLE as exc:
                raise DatabaseUnavailable from exc
            except _BAD_ROW:
                dropped += 1
        logger.error(
            "store batch had a bad row; stored one by one and dropped %d",
            dropped,
            extra={
                "_obs": {
                    "event": "store_batch_row_rejected",
                    "log_group": "system",
                    "payload": {
                        "dropped": dropped,
                        "reports": len(batch.reports),
                        "hub_statuses": len(batch.hub_statuses),
                        "acks": len(batch.acks),
                        "error_type": type(first_error).__name__,
                    },
                }
            },
        )


def _singles(batch: IngestBatch) -> list[IngestBatch]:
    """묶음을 한 건짜리 묶음들로 편다 — 허브 하나씩 · 보고 하나씩 · ACK 하나씩.

    whitelist 는 제 허브의 hub_status 와 함께 간다. usecase 가 대장을 지난 허브의 것만 저장한다.
    """
    singles = [
        IngestBatch(
            hub_statuses=[hub],
            whitelists=[item for item in batch.whitelists if item.hub_mac == hub],
            reports=[],
            acks=[],
        )
        for hub in dict.fromkeys(batch.hub_statuses)
    ]
    singles += [
        IngestBatch(hub_statuses=[], whitelists=[], reports=[report], acks=[]) for report in batch.reports
    ]
    singles += [IngestBatch(hub_statuses=[], whitelists=[], reports=[], acks=[ack]) for ack in batch.acks]
    return singles
