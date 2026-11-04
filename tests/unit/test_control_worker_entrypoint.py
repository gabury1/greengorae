"""`app.entrypoints.control_worker` — 제어 워커 프로세스의 진입점.

`main` 이 최상위다. 프로세스 틀 안에서 수동 · 자동 명령 큐를 붙여 조립하고, 시그널과 루프(`serve`)를 쥔다.
consumer 는 한 바퀴(`run_once`)만 안다.
"""

import asyncio
import logging
from contextlib import contextmanager

import pytest

import app.entrypoints.control_worker.__main__ as entry


class _Settings:
    def __init__(self, manual: str = "http://q/manual", auto: str = "http://q/auto") -> None:
        self.manual_command_queue_url = manual
        self.auto_command_queue_url = auto
        self.control_worker_wait_seconds = 5
        self.control_worker_receive_max = 10
        self.sqs_endpoint_url = "http://q"
        self.aws_region = "elasticmq"
        self.mqtt_broker_host = "broker"
        self.mqtt_broker_port = 1883


class _Publisher:
    def __init__(self, events: list[str]) -> None:
        self.events = events

    async def connect(self) -> None:
        self.events.append("connect")

    async def disconnect(self) -> None:
        self.events.append("disconnect")


@pytest.fixture()
def events(monkeypatch) -> list[str]:
    events: list[str] = []

    @contextmanager
    def fake_runtime(settings):
        events.append("enter")
        try:
            yield object()
        finally:
            events.append("exit")

    def fake_client(**kwargs):
        events.append(f"client:read_timeout={kwargs['read_timeout_seconds']}")
        return object()

    def fake_build(settings, *, manual_command, auto_command, publisher):
        events.append(f"build:{manual_command.queue_url}|{auto_command.queue_url}")
        return object()

    async def fake_serve(consumer, stopping):
        events.append("serve")

    monkeypatch.setattr(entry, "runtime", fake_runtime)
    monkeypatch.setattr(entry, "make_sqs_client", fake_client)
    monkeypatch.setattr(entry, "build", fake_build)
    monkeypatch.setattr(entry, "serve", fake_serve)
    monkeypatch.setattr(entry, "MqttPublisher", lambda host, port: _Publisher(events))
    monkeypatch.setattr(entry.signal, "signal", lambda signum, handler: events.append(f"signal:{signum}"))
    return events


def test_main_builds_both_queues_and_serves(monkeypatch, events) -> None:
    monkeypatch.setattr(entry, "Settings", lambda: _Settings())

    assert entry.main() == 0
    assert events[0] == "enter" and events[-1] == "exit"
    # 읽기 상한은 long poll 대기보다 커야 한다(저장 워커와 같은 까닭).
    assert "client:read_timeout=10" in events
    assert "build:http://q/manual|http://q/auto" in events
    # 브로커 연결은 루프를 도는 동안만 열려 있다.
    assert events.index("connect") < events.index("serve") < events.index("disconnect")


@pytest.mark.parametrize("missing", ["manual", "auto"])
def test_main_refuses_to_start_without_both_queue_urls(monkeypatch, events, missing) -> None:
    urls = {"manual": "http://q/manual", "auto": "http://q/auto", missing: ""}
    monkeypatch.setattr(entry, "Settings", lambda: _Settings(**urls))

    assert entry.main() == 2
    assert "serve" not in events


class _Consumer:
    def __init__(self, stopping: asyncio.Event, fail_first: bool) -> None:
        self.rounds = 0
        self.stopping = stopping
        self.fail_first = fail_first

    async def run_once(self) -> None:
        self.rounds += 1
        if self.rounds == 1 and self.fail_first:
            raise RuntimeError("queue unreachable")
        if self.rounds == 3:
            self.stopping.set()


@pytest.mark.asyncio
async def test_serve_keeps_going_after_a_failed_round_and_stops_on_the_flag(caplog) -> None:
    stopping = asyncio.Event()
    consumer = _Consumer(stopping, fail_first=True)

    with caplog.at_level(logging.ERROR):
        await entry.serve(consumer, stopping)

    assert consumer.rounds == 3
    assert any(getattr(r, "_obs", {}).get("event") == "control_round_failed" for r in caplog.records)


@pytest.mark.asyncio
async def test_run_closes_the_broker_connection_even_when_serving_fails(monkeypatch) -> None:
    events: list[str] = []

    async def failing_serve(consumer, stopping):
        raise RuntimeError("boom")

    monkeypatch.setattr(entry, "serve", failing_serve)

    with pytest.raises(RuntimeError):
        await entry.run(object(), _Publisher(events), asyncio.Event())

    assert events == ["connect", "disconnect"]
