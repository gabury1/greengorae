"""`ControlJob` — 제어 큐 메시지 한 건의 본문. 종류는 둘(manual · scheduled), 큐는 둘(manual · auto)이다.

계약 원본은 판 문서 `2단계 — 제어 워커` 「메시지 계약」이다.
"""

import json
from datetime import UTC, datetime
from uuid import UUID

import pytest

from app.core.ports.contracts.control_job import (
    ControlJob,
    ManualControlJob,
    ScheduledControlJob,
)
from app.core.ports.contracts.queue_job import QueueName

COMMAND = UUID("019701ce-0000-7000-8000-000000000001")
OTHER = UUID("019701ce-0000-7000-8000-000000000002")
TICK = datetime(2026, 10, 31, 3, 5, tzinfo=UTC)


@pytest.mark.parametrize(
    "job",
    [
        ManualControlJob(command_id=COMMAND),
        ScheduledControlJob(tick_at=TICK, k=0, part=0, command_ids=[COMMAND, OTHER]),
    ],
)
def test_json_round_trip_keeps_the_kind(job: ControlJob) -> None:
    back = ControlJob.from_json(job.to_json())

    assert back == job
    assert type(back) is type(job)


def test_manual_body_is_the_contract_shape() -> None:
    body = json.loads(ManualControlJob(command_id=COMMAND).to_json())

    assert body == {"version": 1, "kind": "manual", "command_id": str(COMMAND)}


def test_scheduled_body_keeps_the_command_order() -> None:
    body = json.loads(ScheduledControlJob(tick_at=TICK, k=3, part=1, command_ids=[OTHER, COMMAND]).to_json())

    assert body["kind"] == "scheduled"
    assert body["command_ids"] == [str(OTHER), str(COMMAND)]
    assert (body["k"], body["part"]) == (3, 1)
    assert datetime.fromisoformat(body["tick_at"]) == TICK


@pytest.mark.parametrize(
    ("job", "queue_name"),
    [
        (ManualControlJob(command_id=COMMAND), QueueName.MANUAL_COMMAND),
        (ScheduledControlJob(tick_at=TICK, k=0, part=0, command_ids=[COMMAND]), QueueName.AUTO_COMMAND),
    ],
)
def test_queue_splits_people_from_ticks(job: ControlJob, queue_name: QueueName) -> None:
    # 사람이 누른 것(수동 제어 · 설정 · 화이트리스트)은 수동 명령 큐에, 틱이 계산한 묶음은 자동 명령 큐에 넣는다.
    assert job.queue_name == queue_name


@pytest.mark.parametrize(
    "text",
    [
        "not json",
        json.dumps({"version": 2, "kind": "manual", "command_id": str(COMMAND)}),
        json.dumps({"version": 1, "kind": "watchdog"}),
        json.dumps({"version": 1, "kind": "manual"}),
        json.dumps({"version": 1, "kind": "scheduled", "tick_at": TICK.isoformat(), "k": 0, "part": 0}),
    ],
)
def test_from_json_rejects_what_it_does_not_know(text: str) -> None:
    with pytest.raises(ValueError):
        ControlJob.from_json(text)


def test_tick_at_must_carry_a_time_zone() -> None:
    with pytest.raises(ValueError):
        ScheduledControlJob(tick_at=datetime(2026, 10, 31, 3, 5), k=0, part=0, command_ids=[COMMAND])
