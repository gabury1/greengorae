"""`app.main.lifespan` — 앱 안 MQTT 를 켜면 브로커에 못 붙을 때 기동을 멈추고, 끄면 브로커를 보지 않고 뜬다.

`app.main` 은 import 때 루트 로거를 갈아 끼운다(`setup_logging`). 이 프로세스의 다른 테스트 로그에
번지지 않게 새 인터프리터에서 돌린다(`test_tracing.py` 와 같은 방식).
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

_HARNESS = """
import asyncio, sys
from types import SimpleNamespace
from fastapi import FastAPI
import app.main as main

events = []

class Publisher:
    def __init__(self, fail):
        self.fail = fail
    async def connect(self):
        events.append("connect")
        if self.fail:
            raise OSError("broker down")
    async def disconnect(self):
        events.append("disconnect")

class Subscriber:
    async def run(self):
        events.append("subscribe")
        await asyncio.sleep(3600)

class Tick:
    def start(self, *, enabled):
        return None

class Engine:
    def dispose(self):
        events.append("dispose")

def fake_container(publisher, subscriber):
    return SimpleNamespace(
        publisher=publisher, subscriber=subscriber, engine=Engine(),
        zone_schedule_tick=Tick(), watchdog_tick=Tick(),
    )

async def no_sleep(seconds):
    return None

async def run(mqtt_enabled, fail):
    main.settings = main.settings.model_copy(update={"app_mqtt_enabled": mqtt_enabled})
    publisher = Publisher(fail) if mqtt_enabled else None
    subscriber = Subscriber() if mqtt_enabled else None
    main.build_app_container = lambda settings: fake_container(publisher, subscriber)
    main.setup_tracing = lambda settings, app, engine: None
    real_sleep = asyncio.sleep
    if fail:
        # 재시도 간격(2초 × 10)을 건너뛴다. 구독 task 가 도는 경우에는 진짜 sleep 이 필요하다.
        main.asyncio.sleep = no_sleep
    try:
        async with main.lifespan(FastAPI()):
            # 구독 task 가 한 번 돌 틈을 준다.
            await real_sleep(0.05)
            events.append("serving")
    except RuntimeError:
        events.append("abort")

mode = sys.argv[1]
mqtt_enabled, fail = {"off": (False, True), "on-down": (True, True), "on-up": (True, False)}[mode]
asyncio.run(run(mqtt_enabled, fail))
print("EVENTS=" + ",".join(events))
"""


def _run(mode: str) -> list[str]:
    result = subprocess.run(
        [sys.executable, "-c", _HARNESS, mode],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    line = next(line for line in result.stdout.splitlines() if line.startswith("EVENTS="))
    return line.removeprefix("EVENTS=").split(",")


def test_mqtt_off_starts_without_touching_the_broker() -> None:
    events = _run("off")

    assert "serving" in events
    assert "connect" not in events
    assert "subscribe" not in events
    assert "disconnect" not in events
    assert "abort" not in events


def test_mqtt_on_still_aborts_startup_when_the_broker_never_answers() -> None:
    events = _run("on-down")

    assert events.count("connect") == 10
    assert "abort" in events
    assert "serving" not in events


def test_mqtt_on_connects_subscribes_and_disconnects_on_exit() -> None:
    events = _run("on-up")

    assert events[0] == "connect"
    assert "subscribe" in events
    assert events.index("serving") < events.index("disconnect")
