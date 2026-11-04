"""`ScheduleJob` — `schedule_trigger` · `schedule_bucket` 큐에 실리는 메시지 본문. 종류 둘(trigger · bucket)이 큐를 하나씩 쓴다.

계약 실물은 판 문서 `2단계 — 스케줄러 워커` 「메시지 계약」이다.
"""

import json
from datetime import UTC, datetime, timedelta, timezone

import pytest

from app.core.ports.contracts.queue_job import QueueName
from app.core.ports.contracts.schedule_job import ScheduleBucketJob, ScheduleJob, ScheduleTriggerJob

TICK = datetime(2026, 10, 31, 3, 5, tzinfo=UTC)


@pytest.mark.parametrize(
    "job",
    [
        ScheduleTriggerJob(tick_at=TICK, buckets=4),
        ScheduleBucketJob(tick_at=TICK, buckets=4, k=3),
    ],
)
def test_json_round_trip_keeps_the_kind(job: ScheduleJob) -> None:
    back = ScheduleJob.from_json(job.to_json())

    assert back == job
    assert type(back) is type(job)


def test_trigger_body_is_the_contract_shape() -> None:
    body = json.loads(ScheduleTriggerJob(tick_at=TICK, buckets=1).to_json())

    assert body.keys() == {"version", "kind", "tick_at", "buckets"}
    assert (body["version"], body["kind"], body["buckets"]) == (1, "trigger", 1)
    assert body["tick_at"].endswith("Z")
    assert datetime.fromisoformat(body["tick_at"]) == TICK


def test_bucket_body_is_the_contract_shape() -> None:
    body = json.loads(ScheduleBucketJob(tick_at=TICK, buckets=4, k=2).to_json())

    assert body.keys() == {"version", "kind", "tick_at", "buckets", "k"}
    assert (body["kind"], body["buckets"], body["k"]) == ("bucket", 4, 2)


def test_eventbridge_input_is_read_as_a_trigger() -> None:
    # EventBridge 는 `<aws.scheduler.scheduled-time>` 을 초까지 · Z 로 채운다.
    job = ScheduleJob.from_json(
        '{"version": 1, "kind": "trigger", "tick_at": "2026-10-31T03:05:00Z", "buckets": 1}'
    )

    assert job == ScheduleTriggerJob(tick_at=TICK, buckets=1)


def test_tick_at_keeps_the_instant_across_time_zones() -> None:
    kst = TICK.astimezone(timezone(timedelta(hours=9)))

    assert ScheduleJob.from_json(ScheduleTriggerJob(tick_at=kst, buckets=1).to_json()).tick_at == TICK


@pytest.mark.parametrize(
    ("job", "queue_name"),
    [
        (ScheduleTriggerJob(tick_at=TICK, buckets=1), QueueName.SCHEDULE_TRIGGER),
        (ScheduleBucketJob(tick_at=TICK, buckets=1, k=0), QueueName.SCHEDULE_BUCKET),
    ],
)
def test_each_kind_goes_to_its_own_queue(job: ScheduleJob, queue_name: QueueName) -> None:
    assert job.queue_name == queue_name


@pytest.mark.parametrize(
    "text",
    [
        "not json",
        json.dumps({"version": 2, "kind": "trigger", "tick_at": "2026-10-31T03:05:00Z", "buckets": 1}),
        json.dumps({"version": 1, "kind": "manual", "command_id": "019701ce-0000-7000-8000-000000000001"}),
        json.dumps({"version": 1, "kind": "trigger", "tick_at": "2026-10-31T03:05:00Z"}),
        json.dumps({"version": 1, "kind": "bucket", "tick_at": "2026-10-31T03:05:00Z", "buckets": 4}),
        json.dumps({"version": 1, "kind": "trigger", "tick_at": "2026-10-31T03:05:00", "buckets": 1}),
    ],
)
def test_from_json_rejects_what_it_does_not_know(text: str) -> None:
    with pytest.raises(ValueError):
        ScheduleJob.from_json(text)


def test_tick_at_must_carry_a_time_zone() -> None:
    with pytest.raises(ValueError):
        ScheduleTriggerJob(tick_at=datetime(2026, 10, 31, 3, 5), buckets=1)


@pytest.mark.parametrize("buckets", [0, -1])
def test_buckets_must_be_at_least_one(buckets: int) -> None:
    with pytest.raises(ValueError):
        ScheduleTriggerJob(tick_at=TICK, buckets=buckets)


@pytest.mark.parametrize("k", [-1, 4])
def test_k_must_be_one_of_the_buckets(k: int) -> None:
    with pytest.raises(ValueError):
        ScheduleBucketJob(tick_at=TICK, buckets=4, k=k)
