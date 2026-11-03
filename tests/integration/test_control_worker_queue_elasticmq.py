"""제어 워커의 수동 · 자동 명령 큐를 진짜 SQS API(ElasticMQ)로 잰다 — 넣는 쪽 `SqsJobQueue` 와 꺼내는 쪽
`ControlJobConsumer`.

- 수동 · 자동 명령 큐에 메시지를 하나씩 넣으면 첫 바퀴는 수동 것만, 둘째 바퀴가 자동 것을 꺼낸다
- 핸들러가 끝낸 메시지는 지워지고, 실패한 메시지는 가시성 시간이 끝나면 다시 보인다

핸들러는 받은 작업을 적어 두는 함수다. DB 와 브로커를 쓰는 진짜 핸들러는 아직 없다.
접속은 `TEMPIO_TEST_SQS_ENDPOINT_URL`. 없으면 skip, `TEMPIO_REQUIRE_SQS=1` 이면 실패한다.
큐는 테스트가 만들고 지운다.
"""

from __future__ import annotations

import os
import time
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest

from app.core.adapters.outbound.queue.sqs_job_queue import SqsJobQueue
from app.core.adapters.outbound.queue.sqs_message_queue import SqsMessageQueue, make_sqs_client
from app.core.ports.contracts.control_job import ControlJob, ManualControlJob, ScheduledControlJob
from app.entrypoints.control_worker.consumer import ControlJobConsumer

ENDPOINT_ENV = "TEMPIO_TEST_SQS_ENDPOINT_URL"
REQUIRE_ENV = "TEMPIO_REQUIRE_SQS"
VISIBILITY_SECONDS = 1
COMMAND = UUID("019701ce-0000-7000-8000-000000000041")
TICK = datetime(2026, 10, 31, 3, 5, tzinfo=UTC)


def _endpoint_url() -> str:
    url = os.environ.get(ENDPOINT_ENV, "")
    if url:
        return url
    reason = f"{ENDPOINT_ENV} 가 없어 제어 큐 통합 테스트를 건너뛴다"
    if os.environ.get(REQUIRE_ENV) == "1":
        raise RuntimeError(f"{REQUIRE_ENV}=1 — {reason}")
    pytest.skip(reason)


@pytest.fixture()
def queues():
    client = make_sqs_client(endpoint_url=_endpoint_url(), region="elasticmq", read_timeout_seconds=10)
    urls = [
        client.create_queue(
            QueueName=f"control-{queue}-{uuid4().hex[:10]}",
            Attributes={"VisibilityTimeout": str(VISIBILITY_SECONDS)},
        )["QueueUrl"]
        for queue in ("manual", "auto")
    ]
    try:
        yield tuple(SqsMessageQueue(client=client, queue_url=url) for url in urls)
    finally:
        for url in urls:
            client.delete_queue(QueueUrl=url)


class _Handler:
    def __init__(self, fail: bool = False) -> None:
        self.handled: list[ControlJob] = []
        self.fail = fail

    async def __call__(self, job: ControlJob) -> None:
        self.handled.append(job)
        if self.fail:
            raise RuntimeError("broker down")


def _visible(queue: SqsMessageQueue) -> int:
    attributes = queue.client.get_queue_attributes(
        QueueUrl=queue.queue_url,
        AttributeNames=["ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible"],
    )["Attributes"]
    return int(attributes["ApproximateNumberOfMessages"]) + int(
        attributes["ApproximateNumberOfMessagesNotVisible"]
    )


@pytest.mark.asyncio
async def test_manual_first_then_auto_and_finished_jobs_are_deleted(queues) -> None:
    manual, auto = queues
    pressed = ManualControlJob(command_id=COMMAND)
    bundle = ScheduledControlJob(tick_at=TICK, k=0, part=0, command_ids=[COMMAND])
    producer = SqsJobQueue(manual_command=manual, auto_command=auto)
    await producer.enqueue(bundle)
    await producer.enqueue(pressed)
    handler = _Handler()
    consumer = ControlJobConsumer(
        manual_command=manual, auto_command=auto, handle=handler, receive_max=10, wait_seconds=1
    )

    await consumer.run_once()
    await consumer.run_once()

    assert handler.handled == [pressed, bundle]
    assert (_visible(manual), _visible(auto)) == (0, 0)


@pytest.mark.asyncio
async def test_a_failed_job_comes_back_after_visibility(queues) -> None:
    manual, auto = queues
    job = ManualControlJob(command_id=COMMAND)
    await SqsJobQueue(manual_command=manual, auto_command=auto).enqueue(job)

    await ControlJobConsumer(
        manual_command=manual, auto_command=auto, handle=_Handler(fail=True), receive_max=10, wait_seconds=0
    ).run_once()
    time.sleep(VISIBILITY_SECONDS + 0.3)
    again = manual.dequeue(10, 0)

    assert [ControlJob.from_json(message.body) for message in again] == [job]
    assert again[0].received_count == 2
