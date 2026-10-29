"""저장 워커 · 큐 consumer — 보고 큐에서 꺼내 원문을 가르고, usecase 가 끝난 뒤에만 지운다.

HTTP 라우터와 같은 자리(밖에서 안으로 부르는 쪽)다. 큐를 다루는 일은 여기, 원문을 가르는 일은
`report_parser.py`, 차례는 usecase 가 진다.
"""

import logging

from app.core.ports.contracts.queue_message import ReportBatch, ReportItem
from app.core.ports.external.message_queue import MessageQueue
from app.entrypoints.store_worker.report_parser import ReportParser
from app.entrypoints.store_worker.store_report_batch_usecase import StoreReportBatchUsecase

logger = logging.getLogger(__name__)


class SqsReportConsumer:
    def __init__(
        self,
        queue: MessageQueue,
        usecase: StoreReportBatchUsecase,
        *,
        receive_max: int,
        wait_seconds: int,
    ):
        self.queue = queue
        self.usecase = usecase
        self.receive_max = receive_max
        self.wait_seconds = wait_seconds
        self.parser = ReportParser()

    def run_once(self) -> None:
        """한 바퀴 — 꺼내기 → 가르기 → usecase → 지우기.

        1. 최대 `receive_max` 통을 꺼낸다. 비었으면 끝
        2. 통마다 봉투(`ReportBatch`)를 연다. 못 열면(모르는 `v` · 깨진 JSON) 그 통은 지우지
           않는다 — 수신 쪽 버그라 지우면 잃고, 남겨 두면 받은 횟수가 차서 DLQ 로 간다
        3. 모은 원문을 파서가 종류별로 갈라 묶음 하나로 만든다. 원문이 깨진 것은 파서가 로그 뒤
           버린다 — 다시 받아도 깨져 있으니 통은 지운다
        4. usecase 에 묶음 하나로 넘긴다. **예외가 나면 아무것도 지우지 않는다**(C1)
        5. 봉투를 연 통을 지운다
        """
        # 1
        messages = self.queue.dequeue(self.receive_max, self.wait_seconds)
        if not messages:
            return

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
        self.usecase.execute(batch)
        self.queue.complete(handles)
