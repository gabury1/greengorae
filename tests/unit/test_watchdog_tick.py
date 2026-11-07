"""adapters/inbound — 와치독 틱의 타이머 계약. 운영에서 EventBridge 가 하는 일(1분 경계마다 점검 한 통)을 앱 안에서 한다.

재는 것은 존 시간표 틱(`test_zone_schedule_tick.py`)과 같다 — 경계에 정렬 · 정각에 0 을 안 냄 · 한 번
도는 것과 루프가 갈림 · 자고 나서 일함 · 한 번이 터져도 루프가 삶 · 플래그가 켜져 있을 때만 뜸.
"""

import asyncio
import logging
from datetime import datetime, timezone

import pytest

from app.core.adapters.inbound.watchdog_tick import WatchdogTick
from app.core.ports.contracts.watchdog_job import WatchdogJob

INTERVAL_SECONDS = 60
WOKE_AT = datetime(2026, 8, 24, 22, 5, 0, 400000, tzinfo=timezone.utc)
BOUNDARY = datetime(2026, 8, 24, 22, 5, 0, tzinfo=timezone.utc)


class RecordingJobQueue:
    def __init__(self, *, raises: bool = False):
        self.raises = raises
        self.jobs: list = []

    async def enqueue(self, job) -> None:
        self.jobs.append(job)
        if self.raises:
            raise RuntimeError("점검을 못 넣었다")


def _tick(job_queue=None) -> WatchdogTick:
    return WatchdogTick(job_queue or RecordingJobQueue(), INTERVAL_SECONDS)


class TestBoundaryAlignment:
    def test_경계까지_남은_초를_낸다(self):
        now = datetime(2026, 8, 25, 7, 2, 13, tzinfo=timezone.utc)
        assert _tick().seconds_until_next_boundary(now) == pytest.approx(47.0)

    def test_경계_정각이면_한_주기를_통째로_낸다(self):
        now = datetime(2026, 8, 25, 7, 5, 0, tzinfo=timezone.utc)
        assert _tick().seconds_until_next_boundary(now) == float(INTERVAL_SECONDS)

    def test_기다린_뒤의_시각이_경계에_선다(self):
        now = datetime(2026, 8, 25, 7, 2, 13, 400000, tzinfo=timezone.utc)
        waited = _tick().seconds_until_next_boundary(now)
        assert 0 < waited <= INTERVAL_SECONDS
        assert (now.timestamp() + waited) % INTERVAL_SECONDS == pytest.approx(0.0, abs=1e-6)


class TestDelegation:
    @pytest.mark.asyncio
    async def test_한_번_돌면_깨어난_시각이_속한_경계를_든_점검을_한_통_넣는다(self):
        job_queue = RecordingJobQueue()
        await _tick(job_queue).tick(WOKE_AT)
        assert job_queue.jobs == [WatchdogJob(at=BOUNDARY)]

    @pytest.mark.asyncio
    async def test_넣은_점검을_관측_로그에_싣는다(self, caplog):
        with caplog.at_level(logging.INFO):
            await _tick().tick(WOKE_AT)
        payloads = [r._obs["payload"] for r in caplog.records if hasattr(r, "_obs")]
        assert payloads[-1] == {"at": BOUNDARY.isoformat()}


class TestLoop:
    @pytest.mark.asyncio
    async def test_자고_나서_일하고_한_번이_터져도_다음_경계를_기다린다(self, monkeypatch):
        job_queue = RecordingJobQueue(raises=True)
        jobs_at_each_sleep: list[int] = []

        async def _fake_sleep(seconds: float) -> None:
            jobs_at_each_sleep.append(len(job_queue.jobs))
            if len(jobs_at_each_sleep) == 3:
                raise asyncio.CancelledError

        monkeypatch.setattr(asyncio, "sleep", _fake_sleep)
        with pytest.raises(asyncio.CancelledError):
            await _tick(job_queue).run()
        # 첫 잠 앞에서 0 — 기동하자마자 돌지 않는다. 넣기가 터져도 다음 잠으로 간다.
        assert jobs_at_each_sleep == [0, 1, 2]


class TestStart:
    @pytest.mark.asyncio
    async def test_켜져_있으면_루프를_태스크로_띄운다(self, monkeypatch):
        tick = _tick()
        ran: list[int] = []

        async def _run() -> None:
            ran.append(1)

        monkeypatch.setattr(tick, "run", _run)
        await tick.start(enabled=True)
        assert ran == [1]

    @pytest.mark.asyncio
    async def test_꺼져_있으면_띄우지_않는다(self, monkeypatch):
        tick = _tick()
        ran: list[int] = []

        async def _run() -> None:
            ran.append(1)

        monkeypatch.setattr(tick, "run", _run)
        assert tick.start(enabled=False) is None
        await asyncio.sleep(0)
        assert ran == []
