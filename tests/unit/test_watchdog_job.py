"""`WatchdogJob` — `watchdog_check` 큐에 실리는 메시지 본문. EventBridge(로컬은 앱 안 틱)가 1분마다 한 통 넣는다.

계약 실물은 판 문서 `2단계 — 와치독 워커` 「메시지 계약」이다.
"""

import json
from datetime import UTC, datetime, timedelta, timezone

import pytest

from app.core.ports.contracts.queue_job import QueueName
from app.core.ports.contracts.watchdog_job import WatchdogJob

AT = datetime(2026, 10, 31, 3, 4, tzinfo=UTC)


def test_json_round_trip() -> None:
    job = WatchdogJob(at=AT)

    assert WatchdogJob.from_json(job.to_json()) == job


def test_body_is_the_contract_shape() -> None:
    body = json.loads(WatchdogJob(at=AT).to_json())

    assert body.keys() == {"version", "kind", "at"}
    assert (body["version"], body["kind"]) == (1, "watchdog")
    assert body["at"].endswith("Z")
    assert datetime.fromisoformat(body["at"]) == AT


def test_eventbridge_input_is_read() -> None:
    # EventBridge 는 `<aws.scheduler.scheduled-time>` 을 초까지 · Z 로 채운다.
    job = WatchdogJob.from_json('{"version": 1, "kind": "watchdog", "at": "2026-10-31T03:04:00Z"}')

    assert job == WatchdogJob(at=AT)


def test_at_keeps_the_instant_across_time_zones() -> None:
    kst = AT.astimezone(timezone(timedelta(hours=9)))

    assert WatchdogJob.from_json(WatchdogJob(at=kst).to_json()).at == AT


def test_goes_to_the_watchdog_check_queue() -> None:
    assert WatchdogJob(at=AT).queue_name == QueueName.WATCHDOG_CHECK


@pytest.mark.parametrize(
    "text",
    [
        "not json",
        json.dumps({"version": 2, "kind": "watchdog", "at": "2026-10-31T03:04:00Z"}),
        json.dumps({"version": 1, "kind": "trigger", "tick_at": "2026-10-31T03:05:00Z", "buckets": 1}),
        json.dumps({"version": 1, "kind": "watchdog"}),
        json.dumps({"version": 1, "kind": "watchdog", "at": "2026-10-31T03:04:00"}),
    ],
)
def test_rejects_what_is_not_a_watchdog_job(text: str) -> None:
    with pytest.raises(ValueError):
        WatchdogJob.from_json(text)


def test_naive_at_is_refused() -> None:
    with pytest.raises(ValueError):
        WatchdogJob(at=datetime(2026, 10, 31, 3, 4))
