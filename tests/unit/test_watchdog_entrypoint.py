"""`app.entrypoints.watchdog` — 와치독 워커 프로세스의 진입점.

`main` 이 최상위다. 프로세스 틀 안에서 큐 둘(와치독 · 수동 명령)을 붙여 조립하고, 시그널과 루프(`serve`)를 쥔다.
consumer 는 한 바퀴(`run_once`)만 안다.
"""

import asyncio
import logging
from contextlib import contextmanager

import pytest

import app.entrypoints.watchdog.__main__ as entry


class _Settings:
    def __init__(self, watchdog: str = "http://q/watchdog", manual: str = "http://q/manual") -> None:
        self.watchdog_check_queue_url = watchdog
        self.manual_command_queue_url = manual
        self.watchdog_wait_seconds = 20
        self.watchdog_receive_max = 10
        self.sqs_endpoint_url = "http://q"
        self.aws_region = "elasticmq"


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

    def fake_client(*, endpoint_url, region, read_timeout_seconds):
        events.append(f"client:read_timeout={read_timeout_seconds}")
        return object()

    def fake_build(settings, *, watchdog_check, manual_command):
        events.append(f"build:{watchdog_check.queue_url}|{manual_command.queue_url}")
        return object()

    async def fake_serve(consumer, stopping):
        events.append("serve")

    monkeypatch.setattr(entry, "runtime", fake_runtime)
    monkeypatch.setattr(entry, "make_sqs_client", fake_client)
    monkeypatch.setattr(entry, "build", fake_build)
    monkeypatch.setattr(entry, "serve", fake_serve)
    monkeypatch.setattr(entry.signal, "signal", lambda signum, handler: events.append(f"signal:{signum}"))
    return events


def test_main_builds_both_queues_and_serves(monkeypatch, events) -> None:
    monkeypatch.setattr(entry, "Settings", lambda: _Settings())

    assert entry.main() == 0
    assert events[0] == "enter" and events[-1] == "exit"
    # 읽기 상한은 long poll 대기보다 커야 한다(다른 워커와 같은 까닭).
    assert "client:read_timeout=25" in events
    assert "build:http://q/watchdog|http://q/manual" in events
    assert "serve" in events


@pytest.mark.parametrize(("watchdog", "manual"), [("", "http://q/manual"), ("http://q/watchdog", "")])
def test_main_refuses_to_start_without_every_queue_url(monkeypatch, events, watchdog, manual) -> None:
    monkeypatch.setattr(entry, "Settings", lambda: _Settings(watchdog=watchdog, manual=manual))

    assert entry.main() == 2
    assert "serve" not in events


class _Consumer:
    def __init__(self, stopping: asyncio.Event) -> None:
        self.rounds = 0
        self.stopping = stopping

    async def run_once(self) -> None:
        self.rounds += 1
        if self.rounds == 1:
            raise RuntimeError("queue unreachable")
        if self.rounds == 3:
            self.stopping.set()


@pytest.mark.asyncio
async def test_serve_keeps_going_after_a_failed_round_and_stops_on_the_flag(caplog) -> None:
    stopping = asyncio.Event()
    consumer = _Consumer(stopping)

    with caplog.at_level(logging.ERROR):
        await entry.serve(consumer, stopping)

    assert consumer.rounds == 3
    assert any(getattr(r, "_obs", {}).get("event") == "watchdog_round_failed" for r in caplog.records)
