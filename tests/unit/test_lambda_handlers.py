"""람다 핸들러 셋 — `app.entrypoints.<워커>.lambda_handler.handler`.

람다는 같은 이미지의 CMD 만 바꿔 `/app/.venv/bin/python -m awslambdaric <핸들러 경로>` 로 띄운다. 핸들러
모듈은 처음 import 될 때 한 번 조립하고(엔진 · SQS 클라이언트 · 발행기 · 라우터), 호출마다 consumer 루프가
쓰는 것과 같은 라우터의 `handle(job)` 에 묶음을 넘긴다.

조립은 import 때 일어나고 루트 로거를 갈아 끼운다. 이 프로세스의 다른 테스트에 번지지 않게 핸들러 모듈은 새
인터프리터에서 import 한다. 라우터 조립(`build_router`)은 이 프로세스에서 직접 잰다.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import pytest

from app.common.config import Settings
from app.core.adapters.outbound.queue.sqs_job_queue import SqsJobQueue
from app.core.ports.contracts.control_job import ManualControlJob
from app.core.ports.contracts.queue_job import QueueName
from app.core.ports.contracts.schedule_job import ScheduleTriggerJob
from app.core.ports.contracts.watchdog_job import WatchdogJob
from app.entrypoints.control_worker.build import build_router as build_control_router
from app.entrypoints.control_worker.router import ControlJobRouter
from app.entrypoints.scheduler.build import build_router as build_schedule_router
from app.entrypoints.scheduler.router import ScheduleJobRouter
from app.entrypoints.watchdog.build import build_router as build_watchdog_router
from app.entrypoints.watchdog.router import WatchdogJobRouter

REPO_ROOT = Path(__file__).resolve().parents[2]
SQS = "http://elasticmq:9324/000000000000"
TICK_AT = datetime(2026, 11, 8, 3, 5, tzinfo=UTC)


# --- 라우터 조립 ---


def test_the_scheduler_router_puts_buckets_and_bundles_on_their_queues() -> None:
    bucket, auto = object(), object()

    router = build_schedule_router(Settings(), schedule_bucket=bucket, auto_command=auto)

    assert isinstance(router, ScheduleJobRouter)
    fan_out_queue = router.fan_out_buckets_usecase.bucket_queue
    assert isinstance(fan_out_queue, SqsJobQueue)
    assert fan_out_queue.queues[QueueName.SCHEDULE_BUCKET] is bucket
    dispatch_queue = router.dispatch_zone_schedule_usecase.job_queue
    assert dispatch_queue.queues[QueueName.AUTO_COMMAND] is auto


def test_the_watchdog_router_requeues_on_the_manual_queue() -> None:
    manual = object()

    router = build_watchdog_router(Settings(), manual_command=manual)

    assert isinstance(router, WatchdogJobRouter)
    assert router.requeue_unsent_commands_usecase.job_queue.queues[QueueName.MANUAL_COMMAND] is manual


def test_the_control_router_sends_through_the_given_publisher() -> None:
    publisher = object()

    router = build_control_router(Settings(), publisher=publisher)

    assert isinstance(router, ControlJobRouter)
    assert router.send_command_usecase.sender.command_service.publisher is publisher
    assert router.send_command_bundle_usecase.sender.command_service.publisher is publisher


# --- 핸들러 모듈 ---

_ENV = {
    "TEMPIO_SQS_ENDPOINT_URL": "http://elasticmq:9324",
    "TEMPIO_SCHEDULE_BUCKET_QUEUE_URL": f"{SQS}/stage3-schedule-bucket",
    "TEMPIO_AUTO_COMMAND_QUEUE_URL": f"{SQS}/stage3-auto",
    "TEMPIO_MANUAL_COMMAND_QUEUE_URL": f"{SQS}/stage3-manual",
    "TEMPIO_MQTT_BROKER_HOST": "mqtt.invalid",
    "AWS_EC2_METADATA_DISABLED": "true",
}

_HARNESS = """
import json, sys, time
started = time.monotonic()
import importlib
module = importlib.import_module(sys.argv[1])
init_seconds = time.monotonic() - started
events = json.loads(sys.argv[2])
handled = []

async def record(job):
    handled.append(job.kind)

out = {"init_seconds": init_seconds}
out["ping"] = module.handler(events["ping"], None)
out["unreadable"] = module.handler(events["unreadable"], None)
module.runner.handle = record
out["valid"] = module.handler(events["valid"], None)
out["handled"] = handled
out["loaded"] = sorted(
    m for m in sys.modules if m.split(".")[0] in ("awslambdaric", "torch", "greengorae_forecast", "app.common.container")
)
out["container_loaded"] = "app.common.container" in sys.modules
print("OUT=" + json.dumps(out))
"""


def _sqs_event(message_id: str, body: str) -> dict:
    return {
        "Records": [
            {
                "messageId": message_id,
                "body": body,
                "attributes": {"ApproximateReceiveCount": "1"},
                "eventSource": "aws:sqs",
            }
        ]
    }


def _run_handler(
    module: str, valid_body: str, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess:
    events = {
        "ping": {"version": 1, "kind": "ping"},
        "unreadable": _sqs_event("bad-1", "not json"),
        "valid": _sqs_event("good-1", valid_body),
    }
    clean_env = {k: v for k, v in os.environ.items() if not k.startswith(("TEMPIO_", "AWS_"))}
    return subprocess.run(
        [sys.executable, "-c", _HARNESS, module, json.dumps(events)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        env=clean_env | (_ENV if env is None else env),
    )


def _out(result: subprocess.CompletedProcess) -> dict:
    assert result.returncode == 0, result.stdout[-2000:] + result.stderr[-2000:]
    line = next(line for line in result.stdout.splitlines() if line.startswith("OUT="))
    return json.loads(line.removeprefix("OUT="))


@pytest.mark.parametrize(
    ("module", "valid_body", "kind"),
    [
        (
            "app.entrypoints.scheduler.lambda_handler",
            ScheduleTriggerJob(tick_at=TICK_AT, buckets=2).to_json(),
            "trigger",
        ),
        (
            "app.entrypoints.control_worker.lambda_handler",
            ManualControlJob(command_id=UUID("019700aa-0000-7000-8000-000000000001")).to_json(),
            "manual",
        ),
        (
            "app.entrypoints.watchdog.lambda_handler",
            WatchdogJob(at=TICK_AT).to_json(),
            "watchdog",
        ),
    ],
)
def test_each_handler_imports_answers_pings_and_routes_a_batch(module, valid_body, kind) -> None:
    out = _out(_run_handler(module, valid_body))

    assert out["ping"] == {"batchItemFailures": []}
    assert out["unreadable"] == {"batchItemFailures": [{"itemIdentifier": "bad-1"}]}
    assert out["valid"] == {"batchItemFailures": []}
    assert out["handled"] == [kind]
    # 람다 런타임 클라이언트 없이 import 된다. 예측 모델(torch)은 첫 예측 때까지 올라오지 않는다.
    # 앱 조립기는 올리지 않는다(진입점 import-linter 계약과 같은 선).
    assert out["loaded"] == []
    assert out["container_loaded"] is False


@pytest.mark.parametrize(
    ("module", "missing"),
    [
        ("app.entrypoints.scheduler.lambda_handler", "TEMPIO_SCHEDULE_BUCKET_QUEUE_URL"),
        ("app.entrypoints.scheduler.lambda_handler", "TEMPIO_AUTO_COMMAND_QUEUE_URL"),
        ("app.entrypoints.watchdog.lambda_handler", "TEMPIO_MANUAL_COMMAND_QUEUE_URL"),
    ],
)
def test_a_handler_refuses_to_initialise_without_its_queue_urls(module, missing) -> None:
    env = {k: v for k, v in _ENV.items() if k != missing}

    result = _run_handler(module, "{}", env=env)

    assert result.returncode != 0
    assert missing in result.stderr


_ARCHIVE_ENV = {
    "TEMPIO_ENV": "local",
    "TEMPIO_DATABASE_URL": "postgresql+psycopg://tempio:tempio@db.invalid:5432/tempio",
    "TEMPIO_SENSOR_ARCHIVE_BUCKET": "sensor-archive-test",
    "AWS_EC2_METADATA_DISABLED": "true",
}

# 보관 람다는 SQS 묶음이 아니라 EventBridge 일정 이벤트를 받는다. usecase 를 가짜로 바꿔 끼우고
# 이벤트 하나를 넘긴다 — DB · S3 에는 붙지 않는다.
_ARCHIVE_HARNESS = """
import json, sys
from datetime import UTC, datetime
import importlib
from app.core.application.ops.result.archive_sensor_readings_result import (
    ArchiveFailure, ArchiveSensorReadingsResult,
)
from app.core.ports.contracts.sensor_chunk import SensorChunk

module = importlib.import_module("app.entrypoints.sensor_archive.lambda_handler")
chunk = SensorChunk(start=datetime(2026, 10, 1, tzinfo=UTC), end=datetime(2026, 10, 2, tzinfo=UTC))
failed = [ArchiveFailure(chunk=chunk, reason="drop: 행 수 불일치")] if sys.argv[1] == "fail" else []
calls = []

class FakeUsecase:
    def execute(self):
        calls.append(1)
        return ArchiveSensorReadingsResult(uploaded=[chunk], dropped=[] if failed else [chunk], failed=failed)

module.usecase = FakeUsecase()
event = {"source": "aws.events", "detail-type": "Scheduled Event", "detail": {}}
out = {"container_loaded": "app.common.container" in sys.modules}
try:
    out["returned"] = module.handler(event, None)
except RuntimeError as exc:
    out["raised"] = str(exc)
out["calls"] = len(calls)
print("OUT=" + json.dumps(out, ensure_ascii=False))
"""


def _run_archive_handler(mode: str, env: dict[str, str]) -> subprocess.CompletedProcess:
    clean_env = {k: v for k, v in os.environ.items() if not k.startswith(("TEMPIO_", "AWS_"))}
    return subprocess.run(
        [sys.executable, "-c", _ARCHIVE_HARNESS, mode],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        env=clean_env | env,
    )


def test_the_archive_handler_runs_the_usecase_once_per_scheduled_event() -> None:
    out = _out(_run_archive_handler("ok", _ARCHIVE_ENV))

    assert out["returned"] == {"uploaded": 1, "dropped": 1}
    assert out["calls"] == 1
    assert out["container_loaded"] is False


def test_the_archive_handler_fails_the_invocation_when_a_chunk_was_kept() -> None:
    out = _out(_run_archive_handler("fail", _ARCHIVE_ENV))

    assert "returned" not in out
    assert "1개를 지우지 못했다" in out["raised"]
    assert "2026-10-01" in out["raised"]


def test_the_archive_handler_refuses_to_initialise_without_a_bucket() -> None:
    env = {k: v for k, v in _ARCHIVE_ENV.items() if k != "TEMPIO_SENSOR_ARCHIVE_BUCKET"}

    result = _run_archive_handler("ok", env)

    assert result.returncode != 0
    assert "TEMPIO_SENSOR_ARCHIVE_BUCKET" in result.stderr
