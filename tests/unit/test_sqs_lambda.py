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
import time
from datetime import datetime, timedelta

import pytest

from app.core.ports.contracts.control_job import ControlJob
from app.core.ports.contracts.schedule_job import ScheduleJob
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
        if self.fail_on and job["n"] in self.fail_on:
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


# ---- 메시지마다 남기는 시각 한 줄 ------------------------------------------------------------------
# 틱 정각부터 허브가 명령을 받기까지의 시간을 가르려면, 메시지가 큐에 들어간 시각(EventBridge · 앞 람다가
# 보낸 시각)과 처음 꺼내진 시각, 람다가 손에 쥔 시각을 메시지마다 알아야 한다. SQS 이벤트 레코드의
# `attributes` 에 앞의 둘이 밀리초 문자열로 이미 들어 있다.

_SENT_MS = 1793000000123  # 2026-10-26T07:33:20.123+00:00
_FIRST_RECEIVED_MS = 1793000004567  # 4.444초 뒤


def _timed_record(
    message_id: str,
    body: str,
    *,
    queue: str = "stage3-schedule-bucket",
    received: str = "1",
) -> dict:
    record = _record(message_id, body, received=received)
    record["eventSourceARN"] = f"arn:aws:sqs:ap-northeast-2:000000000000:{queue}"
    record["attributes"] = {
        "ApproximateReceiveCount": received,
        "SentTimestamp": str(_SENT_MS),
        "SenderId": "AROAEXAMPLE:events",
        "ApproximateFirstReceiveTimestamp": str(_FIRST_RECEIVED_MS),
    }
    return record


def _timing_payloads(caplog, event: str) -> list[dict]:
    return [r._obs["payload"] for r in caplog.records if getattr(r, "_obs", {}).get("event") == event]


def _run_logged(caplog, runner: SqsLambdaRunner, records: list[dict]) -> dict:
    with caplog.at_level(logging.INFO, logger="app.entrypoints.sqs_lambda"):
        return runner({"Records": records}, None)


def test_each_message_leaves_one_line_with_when_it_was_sent_and_first_received(caplog) -> None:
    router = _Router()
    before_ms = int(time.time() * 1000)
    _run_logged(
        caplog,
        _runner(router),
        [_timed_record("a", '{"n": 1}', received="3"), _timed_record("b", '{"n": 2}')],
    )
    after_ms = int(time.time() * 1000)

    lines = [r for r in caplog.records if getattr(r, "_obs", {}).get("event") == "schedule_message_received"]
    assert len(lines) == 2
    assert lines[0].levelno == logging.INFO
    assert lines[0]._obs["log_group"] == "control"
    first = lines[0]._obs["payload"]
    assert first["message_id"] == "a"
    assert first["queue"] == "stage3-schedule-bucket"
    assert first["received_count"] == 3
    assert first["sent_at_ms"] == _SENT_MS
    assert first["sent_at"] == "2026-10-26T07:33:20.123+00:00"
    assert first["first_received_at_ms"] == _FIRST_RECEIVED_MS
    assert first["first_received_at"] == "2026-10-26T07:33:24.567+00:00"
    assert before_ms <= first["started_at_ms"] <= after_ms
    started = datetime.fromisoformat(first["started_at"])
    assert started.utcoffset() == timedelta(0)
    assert int(started.timestamp() * 1000) == first["started_at_ms"]
    assert lines[1]._obs["payload"]["message_id"] == "b"


def test_a_trigger_line_names_the_kind_and_the_tick(caplog) -> None:
    router = _Router()
    runner = SqsLambdaRunner(parse=ScheduleJob.from_json, handle=router.handle, event_prefix="schedule")
    body = '{"version":1,"kind":"trigger","tick_at":"2026-11-08T03:05:00.000000Z","buckets":256}'

    _run_logged(caplog, runner, [_timed_record("t", body, queue="stage3-schedule-trigger")])

    [line] = _timing_payloads(caplog, "schedule_message_received")
    assert line["queue"] == "stage3-schedule-trigger"
    assert line["kind"] == "trigger"
    assert line["tick_at"] == "2026-11-08T03:05:00+00:00"
    assert "k" not in line and "part" not in line


def test_a_bucket_line_also_names_the_bucket(caplog) -> None:
    router = _Router()
    runner = SqsLambdaRunner(parse=ScheduleJob.from_json, handle=router.handle, event_prefix="schedule")
    body = '{"version":1,"kind":"bucket","tick_at":"2026-11-08T03:05:00.000000Z","buckets":256,"k":17}'

    _run_logged(caplog, runner, [_timed_record("b", body)])

    [line] = _timing_payloads(caplog, "schedule_message_received")
    assert line["kind"] == "bucket"
    assert line["tick_at"] == "2026-11-08T03:05:00+00:00"
    assert line["k"] == 17
    assert "part" not in line


def test_an_auto_command_line_names_the_bucket_and_the_part(caplog) -> None:
    router = _Router()
    runner = SqsLambdaRunner(parse=ControlJob.from_json, handle=router.handle, event_prefix="control")
    body = (
        '{"version":1,"kind":"scheduled","tick_at":"2026-11-08T03:05:00.000000Z","k":17,"part":1,'
        '"command_ids":["5b3f3f53-4a3c-4e2b-9a60-1f0f5b9f2a10"]}'
    )

    _run_logged(caplog, runner, [_timed_record("s", body, queue="stage3-auto-command")])

    [line] = _timing_payloads(caplog, "control_message_received")
    assert line["queue"] == "stage3-auto-command"
    assert line["kind"] == "scheduled"
    assert line["tick_at"] == "2026-11-08T03:05:00+00:00"
    assert line["k"] == 17
    assert line["part"] == 1


def test_a_job_without_a_tick_leaves_only_its_kind(caplog) -> None:
    router = _Router()
    runner = SqsLambdaRunner(parse=ControlJob.from_json, handle=router.handle, event_prefix="control")
    body = '{"version":1,"kind":"manual","command_id":"5b3f3f53-4a3c-4e2b-9a60-1f0f5b9f2a10"}'

    _run_logged(caplog, runner, [_timed_record("m", body, queue="stage3-manual-command")])

    [line] = _timing_payloads(caplog, "control_message_received")
    assert line["kind"] == "manual"
    assert "tick_at" not in line and "k" not in line and "part" not in line


def test_an_unreadable_message_still_leaves_its_timing_line(caplog) -> None:
    router = _Router()

    result = _run_logged(caplog, _runner(router), [_timed_record("bad", "not json", received="2")])

    assert result == {"batchItemFailures": [{"itemIdentifier": "bad"}]}
    [line] = _timing_payloads(caplog, "schedule_message_received")
    assert line["message_id"] == "bad"
    assert line["sent_at_ms"] == _SENT_MS
    assert line["received_count"] == 2
    assert "kind" not in line and "tick_at" not in line
    # 해석 실패 줄도 그대로 남는다.
    assert _timing_payloads(caplog, "schedule_job_invalid")


def test_a_record_without_timestamps_still_goes_to_the_router(caplog) -> None:
    router = _Router()
    record = _record("bare", '{"n": 1}')
    record.pop("eventSourceARN")
    record["attributes"] = {}

    result = _run_logged(caplog, _runner(router), [record])

    assert result == {"batchItemFailures": []}
    assert [job["n"] for job in router.handled] == [1]
    [line] = _timing_payloads(caplog, "schedule_message_received")
    assert line["queue"] is None
    assert line["sent_at"] is None and line["sent_at_ms"] is None
    assert line["first_received_at"] is None and line["first_received_at_ms"] is None
    assert line["received_count"] == 0


# ---- 메시지마다 남기는 끝 줄 -------------------------------------------------------------------------
# 버킷 메시지가 끝난 시각이 「버킷 완료」, 자동 명령 묶음이 끝난 시각이 「제어 명령 완료」다. 성공이든
# 실패든 메시지마다 한 줄을 남기고, 시작 줄과 같은 작업 정보를 실어 틱 하나로 모을 수 있게 한다.


class _SlowRouter(_Router):
    async def handle(self, job) -> None:
        await asyncio.sleep(0.02)
        await super().handle(job)


def test_each_message_leaves_a_done_line_with_when_it_finished_and_how_long_it_took(caplog) -> None:
    router = _SlowRouter()
    runner = SqsLambdaRunner(parse=ScheduleJob.from_json, handle=router.handle, event_prefix="schedule")
    body = '{"version":1,"kind":"bucket","tick_at":"2026-11-08T03:05:00.000000Z","buckets":256,"k":17}'

    _run_logged(caplog, runner, [_timed_record("b", body)])
    after_ms = int(time.time() * 1000)

    [start] = _timing_payloads(caplog, "schedule_message_received")
    lines = [r for r in caplog.records if getattr(r, "_obs", {}).get("event") == "schedule_message_done"]
    assert len(lines) == 1
    assert lines[0].levelno == logging.INFO
    assert lines[0]._obs["log_group"] == "control"
    done = lines[0]._obs["payload"]
    assert done["message_id"] == "b"
    assert done["queue"] == "stage3-schedule-bucket"
    assert done["ok"] is True
    assert done["kind"] == "bucket"
    assert done["tick_at"] == "2026-11-08T03:05:00+00:00"
    assert done["k"] == 17
    assert "part" not in done
    assert done["started_at_ms"] == start["started_at_ms"]
    assert done["started_at"] == start["started_at"]
    assert start["started_at_ms"] <= done["finished_at_ms"] <= after_ms
    finished = datetime.fromisoformat(done["finished_at"])
    assert finished.utcoffset() == timedelta(0)
    assert int(finished.timestamp() * 1000) == done["finished_at_ms"]
    assert done["duration_ms"] == done["finished_at_ms"] - done["started_at_ms"]
    assert done["duration_ms"] >= 20


def test_an_auto_command_done_line_names_the_bucket_and_the_part(caplog) -> None:
    router = _Router()
    runner = SqsLambdaRunner(parse=ControlJob.from_json, handle=router.handle, event_prefix="control")
    body = (
        '{"version":1,"kind":"scheduled","tick_at":"2026-11-08T03:05:00.000000Z","k":17,"part":1,'
        '"command_ids":["5b3f3f53-4a3c-4e2b-9a60-1f0f5b9f2a10"]}'
    )

    _run_logged(caplog, runner, [_timed_record("s", body, queue="stage3-auto-command")])

    [done] = _timing_payloads(caplog, "control_message_done")
    assert done["ok"] is True
    assert done["kind"] == "scheduled"
    assert done["tick_at"] == "2026-11-08T03:05:00+00:00"
    assert done["k"] == 17
    assert done["part"] == 1


def test_a_failed_and_an_unreadable_message_leave_a_done_line_that_says_not_ok(caplog) -> None:
    router = _Router(fail_on={3})

    result = _run_logged(
        caplog,
        _runner(router),
        [
            _timed_record("bad", "not json"),
            _timed_record("fails", '{"n": 3}'),
            _timed_record("ok", '{"n": 4}'),
        ],
    )

    assert result == {"batchItemFailures": [{"itemIdentifier": "bad"}, {"itemIdentifier": "fails"}]}
    done = {line["message_id"]: line for line in _timing_payloads(caplog, "schedule_message_done")}
    assert set(done) == {"bad", "fails", "ok"}
    assert done["bad"]["ok"] is False
    assert "kind" not in done["bad"]
    assert done["fails"]["ok"] is False
    assert done["ok"]["ok"] is True
    for line in done.values():
        assert line["finished_at_ms"] >= line["started_at_ms"]


# ── 핑 붙잡기: 같은 시각에 온 핑 N 개가 서로 겹쳐야 실행 환경이 N 개 뜬다 ──


def test_ping_with_hold_waits_that_long_then_returns(monkeypatch) -> None:
    """핑 본문의 `hold_ms` 만큼 바쁜 채로 있다가 돌아간다 — 그동안 온 다른 핑은 다른 실행 환경이 받는다."""
    slept: list[float] = []
    monkeypatch.setattr("app.entrypoints.sqs_lambda.time.sleep", slept.append)
    router = _Router()

    assert _runner(router)({"version": 1, "kind": "ping", "hold_ms": 1500}, None) == {"batchItemFailures": []}

    assert slept == [1.5]
    assert router.handled == []


@pytest.mark.parametrize("hold", [None, 0, -5, "x"])
def test_ping_without_valid_hold_returns_at_once(monkeypatch, hold) -> None:
    """`hold_ms` 가 없거나 0 이하거나 숫자가 아니면 기다리지 않는다(지금까지의 핑과 같다)."""
    slept: list[float] = []
    monkeypatch.setattr("app.entrypoints.sqs_lambda.time.sleep", slept.append)
    event = {"version": 1, "kind": "ping"} | ({} if hold is None else {"hold_ms": hold})

    _runner(_Router())(event, None)

    assert slept == []


def test_ping_hold_is_capped(monkeypatch) -> None:
    """붙잡는 시간은 5초를 넘지 않는다 — 잘못 넣은 값이 람다 시간 상한을 다 쓰지 않게."""
    slept: list[float] = []
    monkeypatch.setattr("app.entrypoints.sqs_lambda.time.sleep", slept.append)

    _runner(_Router())({"version": 1, "kind": "ping", "hold_ms": 600_000}, None)

    assert slept == [5.0]


def test_ping_leaves_one_line(monkeypatch, caplog) -> None:
    """핑마다 `<앞머리>_ping` 한 줄 — 같은 시각 핑 N 개가 실행 환경 몇 개에 퍼졌는지 로그 스트림 수로 센다."""
    monkeypatch.setattr("app.entrypoints.sqs_lambda.time.sleep", lambda s: None)
    caplog.set_level(logging.INFO, logger="app.entrypoints.sqs_lambda")

    _runner(_Router())({"version": 1, "kind": "ping", "hold_ms": 1000}, None)

    [rec] = [r for r in caplog.records if getattr(r, "_obs", {}).get("event") == "schedule_ping"]
    assert rec._obs["payload"] == {"hold_ms": 1000}


# --- 직접 이어 받기 ---

_ARN = "arn:aws:sqs:ap-northeast-2:000000000000:stage3-schedule-bucket"


class _Context:
    def __init__(self, *remaining_ms: int) -> None:
        self.remaining = list(remaining_ms)

    def get_remaining_time_in_millis(self) -> int:
        return self.remaining.pop(0) if len(self.remaining) > 1 else self.remaining[0]


class _FakeSqs:
    def __init__(self, *responses: list[dict]) -> None:
        self.responses = list(responses)
        self.received: list[dict] = []
        self.deleted: list[dict] = []

    def receive_message(self, **kwargs) -> dict:
        self.received.append(kwargs)
        return {"Messages": self.responses.pop(0)} if self.responses else {}

    def delete_message_batch(self, **kwargs) -> dict:
        self.deleted.append(kwargs)
        return {"Successful": [], "Failed": []}


def _message(message_id: str, n: int) -> dict:
    return {
        "MessageId": message_id,
        "ReceiptHandle": f"rh-{message_id}",
        "Body": json.dumps({"n": n}),
        "Attributes": {
            "SentTimestamp": "1000",
            "ApproximateFirstReceiveTimestamp": "2000",
            "ApproximateReceiveCount": "1",
        },
    }


def _draining(
    router: _Router, sqs: _FakeSqs, *, enabled: bool = True, margin_ms: int = 15000, batch: int = 5
):
    return SqsLambdaRunner(
        parse=_parse,
        handle=router.handle,
        event_prefix="schedule",
        self_receive=enabled,
        self_receive_margin_ms=margin_ms,
        self_receive_batch=batch,
        sqs_client=sqs,
    )


def test_self_receive_asks_for_the_configured_batch_even_when_the_mapping_handed_one() -> None:
    """틱 첫머리에 매핑이 메시지 하나만 넘겨도, 이어 받기는 정한 개수만큼 한 번에 받는다."""
    router = _Router()
    sqs = _FakeSqs([_message("x", 2)])
    runner = _draining(router, sqs, batch=5)

    runner({"Records": [_record("a", '{"n": 1}')]}, _Context(60000))

    assert [call["MaxNumberOfMessages"] for call in sqs.received] == [5, 5]


@pytest.mark.parametrize(("batch", "asked"), [(0, 1), (5, 5), (10, 10), (25, 10)])
def test_self_receive_batch_is_clamped_to_what_sqs_accepts(batch: int, asked: int) -> None:
    """SQS 한 번에 받을 수 있는 수는 1 ~ 10 이다."""
    sqs = _FakeSqs()
    runner = _draining(_Router(), sqs, batch=batch)

    runner({"Records": [_record("a", '{"n": 1}')]}, _Context(60000))

    assert sqs.received[0]["MaxNumberOfMessages"] == asked


def test_self_receive_deletes_only_the_succeeded_and_stops_on_an_empty_response() -> None:
    router = _Router(fail_on={3})
    sqs = _FakeSqs([_message("x", 2), _message("y", 3)], [_message("z", 4)])
    runner = _draining(router, sqs)

    result = runner({"Records": [_record("a", '{"n": 1}'), _record("b", '{"n": 5}')]}, _Context(60000))

    assert result == {"batchItemFailures": []}
    assert [job["n"] for job in router.handled] == [1, 5, 2, 3, 4]
    assert len(sqs.received) == 3  # 둘째 응답 뒤 셋째가 빈 응답
    assert sqs.received[0] == {
        "QueueUrl": "https://sqs.ap-northeast-2.amazonaws.com/000000000000/stage3-schedule-bucket",
        "MaxNumberOfMessages": 5,
        "WaitTimeSeconds": 0,
        "AttributeNames": ["All"],
        "MessageAttributeNames": ["All"],
    }
    assert [e["ReceiptHandle"] for e in sqs.deleted[0]["Entries"]] == ["rh-x"]  # y(n=3)는 실패라 남긴다
    assert [e["ReceiptHandle"] for e in sqs.deleted[1]["Entries"]] == ["rh-z"]
    assert all(len({e["Id"] for e in d["Entries"]}) == len(d["Entries"]) for d in sqs.deleted)


def test_self_receive_does_not_delete_when_every_message_fails() -> None:
    router = _Router(fail_on={2})
    sqs = _FakeSqs([_message("x", 2)])
    _draining(router, sqs)({"Records": [_record("a", '{"n": 1}')]}, _Context(60000))
    assert sqs.deleted == []


def test_self_receive_does_not_receive_when_time_is_short() -> None:
    router = _Router()
    sqs = _FakeSqs([_message("x", 2)])
    _draining(router, sqs)({"Records": [_record("a", '{"n": 1}')]}, _Context(15000))
    assert sqs.received == []


def test_self_receive_stops_when_time_runs_short_between_rounds(caplog) -> None:
    router = _Router()
    sqs = _FakeSqs([_message("x", 2)], [_message("y", 3)])
    with caplog.at_level(logging.INFO, logger="app.entrypoints.sqs_lambda"):
        _draining(router, sqs)({"Records": [_record("a", '{"n": 1}')]}, _Context(60000, 20000, 1000))
    assert len(sqs.received) == 2
    summary = _timing_payloads(caplog, "schedule_self_receive_done")[0]
    assert summary == {
        "queue": "stage3-schedule-bucket",
        "received": 2,
        "failed": 0,
        "iterations": 2,
        "stop": "low_time",
    }


def test_self_receive_off_never_calls_receive() -> None:
    router = _Router()
    sqs = _FakeSqs([_message("x", 2)])
    result = _draining(router, sqs, enabled=False)({"Records": [_record("a", '{"n": 1}')]}, _Context(60000))
    assert result == {"batchItemFailures": []}
    assert sqs.received == [] and sqs.deleted == []


def test_self_receive_skipped_without_records_arn_or_context() -> None:
    router = _Router()
    sqs = _FakeSqs([_message("x", 2)])
    runner = _draining(router, sqs)
    runner({"Records": []}, _Context(60000))
    no_arn = _record("a", '{"n": 1}')
    del no_arn["eventSourceARN"]
    runner({"Records": [no_arn]}, _Context(60000))
    runner({"Records": [_record("b", '{"n": 1}')]}, None)
    assert sqs.received == []


def test_self_received_message_logs_the_same_times_and_marks_its_source(caplog) -> None:
    router = _Router()
    sqs = _FakeSqs([_message("x", 2)])
    with caplog.at_level(logging.INFO, logger="app.entrypoints.sqs_lambda"):
        _draining(router, sqs)({"Records": [_record("a", '{"n": 1}')]}, _Context(60000))
    received = _timing_payloads(caplog, "schedule_message_received")
    done = _timing_payloads(caplog, "schedule_message_done")
    assert [p["source"] for p in received] == ["mapping", "self"]
    assert [p["source"] for p in done] == ["mapping", "self"]
    assert received[1]["sent_at_ms"] == 1000 and received[1]["first_received_at_ms"] == 2000
    assert received[1]["queue"] == "stage3-schedule-bucket"
    assert {"started_at_ms", "finished_at_ms", "ok"} <= done[1].keys()


def test_receive_error_keeps_the_mapping_result_and_stops(caplog) -> None:
    class _Broken(_FakeSqs):
        def receive_message(self, **kwargs):
            raise RuntimeError("boom")

    router = _Router(fail_on={1})
    with caplog.at_level(logging.INFO, logger="app.entrypoints.sqs_lambda"):
        result = _draining(router, _Broken())({"Records": [_record("a", '{"n": 1}')]}, _Context(60000))
    assert result == {"batchItemFailures": [{"itemIdentifier": "a"}]}
    assert _timing_payloads(caplog, "schedule_self_receive_done")[0]["stop"] == "receive_error"


@pytest.mark.parametrize(
    ("arn", "endpoint", "expected"),
    [
        (
            "arn:aws:sqs:ap-northeast-2:123456789012:q-1",
            "",
            "https://sqs.ap-northeast-2.amazonaws.com/123456789012/q-1",
        ),
        (
            "arn:aws:sqs:elasticmq:000000000000:q",
            "http://localhost:9324/",
            "http://localhost:9324/000000000000/q",
        ),
        ("arn:aws:sqs:r:0", "", None),
        ("not-an-arn", "", None),
    ],
)
def test_queue_url_is_built_from_the_arn(arn, endpoint, expected) -> None:
    from app.entrypoints.sqs_lambda import queue_url_from_arn

    assert queue_url_from_arn(arn, endpoint) == expected
