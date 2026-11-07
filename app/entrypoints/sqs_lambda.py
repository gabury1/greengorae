"""람다 셋(스케줄러 · 제어 워커 · 와치독)이 같이 쓰는 틀 — SQS 이벤트 묶음 하나를 라우터에 넘긴다.

consumer 루프가 하는 일(꺼내기 · 본문 읽기 · 핸들러 · 끝낸 것만 지우기)에서 꺼내기와 지우기를 람다와 SQS
이벤트 소스 매핑이 대신한다. 여기서는 본문을 읽어 라우터의 `handle(job)` 에 넘기고, 못 읽었거나 핸들러가
실패한 메시지만 `batchItemFailures` 로 돌려준다. 매핑에 `ReportBatchItemFailures` 가 켜져 있어야 그
메시지만 큐에 남는다(꺼져 있으면 응답을 보지 않고 묶음 전체를 지운다).

SQS 묶음이 아닌 이벤트(`Records` 가 없는 것 — EventBridge 핑 `{"version": 1, "kind": "ping"}` 등)는
아무 일도 하지 않고 바로 돌아간다. 실행 환경을 데워 두는 것이 목적이라 DB · 큐에 닿지 않는다.
"""

import asyncio
import logging
from typing import Any, Awaitable, Callable, Generic, TypeVar

logger = logging.getLogger(__name__)

JobT = TypeVar("JobT")


class SqsLambdaRunner(Generic[JobT]):
    """람다 핸들러 한 벌. 이벤트 루프 하나를 쥐고, 같은 실행 환경의 호출마다 그 루프에서 묶음을 돈다.

    루프를 호출마다 새로 만들지 않는 까닭: 제어 워커의 MQTT 발행기처럼 연결을 연 루프에 묶이는 자원이
    있다. 같은 루프를 다시 쓰면 앞 호출에서 연 연결을 다음 호출이 그대로 쓴다(끊겼으면 발행기가 다시 붙는다).
    """

    def __init__(
        self,
        *,
        parse: Callable[[str], JobT],
        handle: Callable[[JobT], Awaitable[None]],
        event_prefix: str,
    ):
        """
        Args:
            parse: 본문 → 작업. 못 읽으면 `ValueError`(pydantic `ValidationError` 포함).
            handle: 라우터의 `handle`. consumer 루프가 쓰는 것과 같은 것이다.
            event_prefix: 관측 이벤트 이름 앞머리. consumer 와 같은 이름(`<앞머리>_job_invalid` ·
                `<앞머리>_job_failed`)으로 남긴다.
        """
        self.parse = parse
        self.handle = handle
        self.event_prefix = event_prefix
        self.loop = asyncio.new_event_loop()

    def __call__(self, event: Any, context: Any) -> dict:
        """람다 핸들러. SQS 묶음이면 처리해 실패한 메시지 id 를, 아니면 빈 목록을 돌려준다."""
        if not (isinstance(event, dict) and "Records" in event):
            return {"batchItemFailures": []}
        return self.loop.run_until_complete(self.handle_batch(event["Records"]))

    async def handle_batch(self, records: list[dict]) -> dict:
        """메시지를 차례로 처리한다. 하나가 실패해도 나머지는 처리하고, 실패한 것만 모아 돌려준다."""
        failures = [record["messageId"] for record in records if not await self.handle_one(record)]
        return {"batchItemFailures": [{"itemIdentifier": message_id} for message_id in failures]}

    async def handle_one(self, record: dict) -> bool:
        """메시지 하나를 읽어 핸들러에 넘긴다. 핸들러가 끝냈으면 참."""
        message_id = record["messageId"]
        received_count = int(record.get("attributes", {}).get("ApproximateReceiveCount", 0))
        try:
            job = self.parse(record["body"])
        except ValueError as exc:
            # 본문을 못 읽는 것은 넣는 쪽의 버그다. 남겨서 DLQ 로 보낸다(consumer 와 같다).
            logger.error(
                "%s job envelope unreadable: %s",
                self.event_prefix,
                exc,
                extra={
                    "_obs": {
                        "event": f"{self.event_prefix}_job_invalid",
                        "log_group": "control",
                        "payload": {
                            "message_id": message_id,
                            "received_count": received_count,
                            "error_type": type(exc).__name__,
                        },
                    }
                },
            )
            return False
        try:
            await self.handle(job)
        except Exception as exc:
            logger.error(
                "%s job failed: %s",
                self.event_prefix,
                exc,
                extra={
                    "_obs": {
                        "event": f"{self.event_prefix}_job_failed",
                        "log_group": "control",
                        "payload": {
                            "message_id": message_id,
                            "received_count": received_count,
                            "kind": getattr(job, "kind", type(job).__name__),
                            "error_type": type(exc).__name__,
                        },
                    }
                },
            )
            return False
        return True
