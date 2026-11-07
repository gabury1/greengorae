"""`app.entrypoints.sqs_lambda` — 람다 셋(스케줄러 · 제어 워커 · 와치독)이 같이 쓰는 SQS 묶음 처리 틀.

SQS 이벤트 하나에 메시지가 여럿 온다. 메시지마다 본문을 읽어 라우터의 `handle(job)` 에 넘기고, 못 읽었거나
핸들러가 실패한 메시지만 `batchItemFailures` 로 돌려준다 — 그 메시지만 큐에 남아 다시 오고, 받은 횟수가
한도를 넘으면 DLQ 로 간다(consumer 루프가 그 메시지를 지우지 않는 것과 같다).
SQS 묶음이 아닌 이벤트(EventBridge 핑)는 아무 일도 하지 않고 바로 돌아간다.
"""

from __future__ import annotations

import asyncio
import json
import logging

import pytest

from app.entrypoints.sqs_lambda import SqsLambdaRunner


def _parse(body: str) -> dict:
    data = json.loads(body)  # json.JSONDecodeError 는 ValueError 다
    if "n" not in data:
        raise ValueError("no n")
    return data


def _record(message_id: str, body: str, received: str = "1") -> dict:
    return {
        "messageId": message_id,
        "receiptHandle": f"rh-{message_id}",
        "body": body,
        "attributes": {"ApproximateReceiveCount": received},
        "eventSource": "aws:sqs",
        "eventSourceARN": "arn:aws:sqs:ap-northeast-2:000000000000:stage3-schedule-bucket",
    }


class _Router:
    def __init__(self, fail_on: set[int] | None = None) -> None:
        self.fail_on = fail_on or set()
        self.handled: list[dict] = []
        self.loops: list[asyncio.AbstractEventLoop] = []

    async def handle(self, job: dict) -> None:
        self.loops.append(asyncio.get_running_loop())
        self.handled.append(job)
        if job["n"] in self.fail_on:
            raise RuntimeError(f"job {job['n']} failed")


def _runner(router: _Router) -> SqsLambdaRunner:
    return SqsLambdaRunner(parse=_parse, handle=router.handle, event_prefix="schedule")


@pytest.mark.parametrize(
    "event",
    [
        {"version": 1, "kind": "ping"},
        # EventBridge 규칙이 그대로 넘기는 예약 이벤트 모양도 묶음이 아니다.
        {"version": "0", "source": "aws.events", "detail-type": "Scheduled Event", "detail": {}},
        {},
    ],
)
def test_an_event_that_is_not_an_sqs_batch_does_nothing(event) -> None:
    router = _Router()

    assert _runner(router)(event, None) == {"batchItemFailures": []}
    assert router.handled == []


def test_every_message_goes_to_the_router_in_order() -> None:
    router = _Router()
    event = {"Records": [_record("a", '{"n": 1}'), _record("b", '{"n": 2}')]}

    assert _runner(router)(event, None) == {"batchItemFailures": []}
    assert [job["n"] for job in router.handled] == [1, 2]


def test_only_the_unreadable_and_the_failed_messages_come_back() -> None:
    router = _Router(fail_on={3})
    event = {
        "Records": [
            _record("ok-1", '{"n": 1}'),
            _record("unreadable", "not json"),
            _record("missing-field", '{"m": 2}'),
            _record("fails", '{"n": 3}'),
            _record("ok-4", '{"n": 4}'),
        ]
    }

    result = _runner(router)(event, None)

    assert result == {
        "batchItemFailures": [
            {"itemIdentifier": "unreadable"},
            {"itemIdentifier": "missing-field"},
            {"itemIdentifier": "fails"},
        ]
    }
    # 실패한 메시지 뒤의 메시지도 처리한다.
    assert [job["n"] for job in router.handled] == [1, 3, 4]


def test_an_empty_batch_has_no_failures() -> None:
    assert _runner(_Router())({"Records": []}, None) == {"batchItemFailures": []}


def test_invocations_share_one_event_loop() -> None:
    # 제어 워커의 MQTT 연결은 그것을 연 이벤트 루프에 묶인다. 호출마다 새 루프면 다음 호출에서 쓸 수 없다.
    router = _Router()
    runner = _runner(router)

    runner({"Records": [_record("a", '{"n": 1}')]}, None)
    runner({"Records": [_record("b", '{"n": 2}')]}, None)

    assert router.loops[0] is router.loops[1]
    assert not router.loops[0].is_closed()


def test_failures_are_logged_with_the_worker_event_names(caplog) -> None:
    router = _Router(fail_on={3})
    event = {"Records": [_record("unreadable", "not json", received="2"), _record("fails", '{"n": 3}')]}

    with caplog.at_level(logging.ERROR, logger="app.entrypoints.sqs_lambda"):
        _runner(router)(event, None)

    events = [r._obs["event"] for r in caplog.records if hasattr(r, "_obs")]
    assert events == ["schedule_job_invalid", "schedule_job_failed"]
    invalid = next(r for r in caplog.records if r._obs["event"] == "schedule_job_invalid")
    assert invalid._obs["payload"]["received_count"] == 2
    assert invalid._obs["payload"]["message_id"] == "unreadable"
