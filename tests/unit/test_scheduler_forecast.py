"""`app.entrypoints.scheduler.forecast` — 자동 큐에 넣기 전에 매장마다 예측 모델을 한 번 돌리는 감싼 큐.

예측 결과는 어디에도 쓰지 않는다. 돌았다는 사실(관측 로그)만 남기고, 모델이 터져도 큐 넣기는 그대로 한다.
"""

import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from app.common.config import Settings
from app.core.ports.contracts.control_job import ManualControlJob, ScheduledControlJob
from app.entrypoints.scheduler import forecast
from app.entrypoints.scheduler.build import build

REPO_ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 11, 8, 3, 0, tzinfo=UTC)
TICK_AT = datetime(2026, 11, 8, 3, 0, tzinfo=UTC)
STORE_A = UUID(int=10)
STORE_B = UUID(int=11)


class _Repo:
    """명령 장부 대역 — `find_many` 부른 것을 공용 기록에 적는다."""

    def __init__(self, calls: list, rows: dict[UUID, UUID | None], fail: bool = False) -> None:
        self.calls = calls
        self.rows = rows
        self.fail = fail

    def find_many(self, command_ids):
        self.calls.append(("find_many", list(command_ids)))
        if self.fail:
            raise RuntimeError("db down")
        return [SimpleNamespace(id=i, store_id=self.rows[i]) for i in command_ids if i in self.rows]


class _Model:
    """예측 모델 대역 — 부른 매장을 공용 기록에 적는다. `fail` 이면 예측이 터진다."""

    def __init__(self, calls: list, fail: bool = False) -> None:
        self.calls = calls
        self.fail = fail

    def site_for(self, store_id: UUID) -> str:
        return "store_a" if store_id.int % 2 == 0 else "center"

    def predict(self, store_id: UUID, now: datetime) -> dict:
        self.calls.append(("predict", store_id))
        if self.fail:
            raise RuntimeError("model broke")
        return {"site": self.site_for(store_id)}


class _Inner:
    """안쪽 큐 대역 — 넣은 작업을 공용 기록에 적는다."""

    def __init__(self, calls: list) -> None:
        self.calls = calls

    async def enqueue(self, job) -> None:
        self.calls.append(("enqueue", job))


def _job(command_ids: list[UUID]) -> ScheduledControlJob:
    return ScheduledControlJob(tick_at=TICK_AT, k=2, part=1, command_ids=command_ids)


def _events(caplog, name: str) -> list[dict]:
    return [r._obs["payload"] for r in caplog.records if getattr(r, "_obs", {}).get("event") == name]


def _queue(calls: list, rows: dict, *, model_fails: bool = False, repo_fails: bool = False):
    return forecast.ForecastingJobQueue(
        _Inner(calls),
        _Repo(calls, rows, fail=repo_fails),
        _Model(calls, fail=model_fails),
        clock=lambda: NOW,
    )


@pytest.mark.asyncio
async def test_runs_the_model_once_per_store_before_putting_the_job_in(caplog) -> None:
    calls: list = []
    a1, a2, b1, orphan = uuid4(), uuid4(), uuid4(), uuid4()
    rows = {a1: STORE_A, a2: STORE_A, b1: STORE_B, orphan: None}
    job = _job([a1, b1, a2, orphan])

    with caplog.at_level("INFO"):
        await _queue(calls, rows).enqueue(job)

    assert calls == [
        ("find_many", [a1, b1, a2, orphan]),
        ("predict", STORE_A),
        ("predict", STORE_B),
        ("enqueue", job),
    ]
    ran = _events(caplog, "scheduler_forecast_ran")
    assert [(p["store_id"], p["site"]) for p in ran] == [(str(STORE_A), "store_a"), (str(STORE_B), "center")]
    for payload in ran:
        assert payload["tick_at"] == TICK_AT.isoformat()
        assert (payload["k"], payload["part"]) == (2, 1)
        assert isinstance(payload["elapsed_ms"], float) and payload["elapsed_ms"] >= 0


@pytest.mark.asyncio
async def test_a_broken_model_is_logged_and_the_job_still_goes_in(caplog) -> None:
    calls: list = []
    a1, b1 = uuid4(), uuid4()
    job = _job([a1, b1])

    await _queue(calls, {a1: STORE_A, b1: STORE_B}, model_fails=True).enqueue(job)

    assert calls[-1] == ("enqueue", job)
    assert [c for c in calls if c[0] == "predict"] == [("predict", STORE_A), ("predict", STORE_B)]
    failed = _events(caplog, "scheduler_forecast_failed")
    assert [(p["phase"], p["store_id"], p["site"]) for p in failed] == [
        ("predict", str(STORE_A), "store_a"),
        ("predict", str(STORE_B), "center"),
    ]
    assert _events(caplog, "scheduler_forecast_ran") == []


@pytest.mark.asyncio
async def test_a_broken_command_lookup_is_logged_and_the_job_still_goes_in(caplog) -> None:
    calls: list = []
    job = _job([uuid4()])

    await _queue(calls, {}, repo_fails=True).enqueue(job)

    assert [c[0] for c in calls] == ["find_many", "enqueue"]
    assert [p["phase"] for p in _events(caplog, "scheduler_forecast_failed")] == ["find_commands"]


@pytest.mark.asyncio
async def test_other_jobs_pass_straight_through() -> None:
    calls: list = []
    job = ManualControlJob(command_id=uuid4())

    await _queue(calls, {}).enqueue(job)

    assert calls == [("enqueue", job)]


@pytest.mark.parametrize(
    ("value", "enabled"),
    [(None, False), ("", False), ("0", False), ("false", False), ("1", True), ("true", True), ("TRUE", True)],
)
def test_flag_is_off_unless_set_true(monkeypatch, value, enabled) -> None:
    if value is None:
        monkeypatch.delenv(forecast.FLAG_ENV, raising=False)
    else:
        monkeypatch.setenv(forecast.FLAG_ENV, value)

    assert forecast.forecast_enabled() is enabled


def _auto_queue_of(consumer):
    return consumer.handle.__self__.dispatch_zone_schedule_usecase.job_queue


def test_build_wraps_the_auto_queue_only_when_the_flag_is_on(monkeypatch) -> None:
    queues = {"schedule_trigger": object(), "schedule_bucket": object(), "auto_command": object()}

    monkeypatch.setenv(forecast.FLAG_ENV, "1")
    wrapped = _auto_queue_of(build(Settings(), **queues))
    monkeypatch.setenv(forecast.FLAG_ENV, "0")
    plain = _auto_queue_of(build(Settings(), **queues))

    assert isinstance(wrapped, forecast.ForecastingJobQueue)
    assert not isinstance(plain, forecast.ForecastingJobQueue)
    assert type(wrapped.inner) is type(plain)


def test_flag_off_build_loads_neither_torch_nor_the_forecast_package() -> None:
    # 같은 프로세스의 다른 테스트가 이미 올렸을 수 있어 새 인터프리터로 본다.
    code = (
        "import sys\n"
        "from app.common.config import Settings\n"
        "from app.entrypoints.scheduler.build import build\n"
        "build(Settings(), schedule_trigger=object(), schedule_bucket=object(), auto_command=object())\n"
        "loaded = sorted(m for m in sys.modules if m.split('.')[0] in ('torch', 'greengorae_forecast'))\n"
        "print(loaded)\n"
        "sys.exit(1 if loaded else 0)\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        env={"PATH": ""},
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_the_real_model_runs_once_for_each_site() -> None:
    pytest.importorskip("greengorae_forecast")
    model = forecast.ForecastModel()

    for store_id, site in ((UUID(int=10), "store_a"), (UUID(int=11), "center")):
        assert model.site_for(store_id) == site
        result = model.predict(store_id, datetime.now(UTC))
        assert result["site"] == site
        assert set(result["temperature_30min_c"]) == set(result["sensor_ids"])
