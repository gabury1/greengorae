"""스케줄러의 두 큐를 진짜 SQS API(ElasticMQ)로 잰다 — `build` 가 조립한 consumer 가 계산 시작 신호를
버킷 작업으로 펼친다.

- 신호 한 통을 넣고 한 바퀴 돌면 버킷 큐에 `buckets` 통이 생기고 신호 큐는 빈다
- 한 주기보다 오래된 신호는 펼치지 않고 지운다

접속은 `TEMPIO_TEST_SQS_ENDPOINT_URL`. 없으면 skip, `TEMPIO_REQUIRE_SQS=1` 이면 실패한다.
큐는 테스트가 만들고 지운다.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from app.common.config import Settings
from app.core.adapters.outbound.queue.sqs_job_queue import SqsJobQueue
from app.core.adapters.outbound.queue.sqs_message_queue import SqsMessageQueue, make_sqs_client
from app.core.ports.contracts.schedule_job import ScheduleBucketJob, ScheduleJob, ScheduleTriggerJob
from app.entrypoints.scheduler.build import build

ENDPOINT_ENV = "TEMPIO_TEST_SQS_ENDPOINT_URL"
REQUIRE_ENV = "TEMPIO_REQUIRE_SQS"


def _endpoint_url() -> str:
    url = os.environ.get(ENDPOINT_ENV, "")
    if url:
        return url
    reason = f"{ENDPOINT_ENV} 가 없어 스케줄 큐 통합 테스트를 건너뛴다"
    if os.environ.get(REQUIRE_ENV) == "1":
        raise RuntimeError(f"{REQUIRE_ENV}=1 — {reason}")
    pytest.skip(reason)


@pytest.fixture()
def queues():
    client = make_sqs_client(endpoint_url=_endpoint_url(), region="elasticmq", read_timeout_seconds=10)
    urls = [
        client.create_queue(QueueName=f"schedule-{queue}-{uuid4().hex[:10]}")["QueueUrl"]
        for queue in ("trigger", "bucket", "auto")
    ]
    try:
        yield tuple(SqsMessageQueue(client=client, queue_url=url) for url in urls)
    finally:
        for url in urls:
            client.delete_queue(QueueUrl=url)


def _visible(queue: SqsMessageQueue) -> int:
    attributes = queue.client.get_queue_attributes(
        QueueUrl=queue.queue_url,
        AttributeNames=["ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible"],
    )["Attributes"]
    return int(attributes["ApproximateNumberOfMessages"]) + int(
        attributes["ApproximateNumberOfMessagesNotVisible"]
    )


def _consumer(trigger: SqsMessageQueue, bucket: SqsMessageQueue, auto: SqsMessageQueue):
    return build(
        Settings(scheduler_wait_seconds=1),
        schedule_trigger=trigger,
        schedule_bucket=bucket,
        auto_command=auto,
    )


@pytest.mark.asyncio
async def test_a_trigger_is_fanned_out_into_bucket_jobs(queues) -> None:
    trigger, bucket, auto = queues
    tick_at = datetime.now(UTC).replace(microsecond=0)
    await SqsJobQueue(schedule_trigger=trigger).enqueue(ScheduleTriggerJob(tick_at=tick_at, buckets=3))

    await _consumer(trigger, bucket, auto).run_once()
    jobs = [ScheduleJob.from_json(message.body) for message in bucket.dequeue(10, 1)]

    assert sorted(jobs, key=lambda job: job.k) == [
        ScheduleBucketJob(tick_at=tick_at, buckets=3, k=k) for k in range(3)
    ]
    assert _visible(trigger) == 0


@pytest.mark.asyncio
async def test_a_stale_trigger_is_deleted_without_bucket_jobs(queues) -> None:
    trigger, bucket, auto = queues
    tick_at = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=10)
    await SqsJobQueue(schedule_trigger=trigger).enqueue(ScheduleTriggerJob(tick_at=tick_at, buckets=3))

    await _consumer(trigger, bucket, auto).run_once()

    assert (_visible(trigger), _visible(bucket)) == (0, 0)
