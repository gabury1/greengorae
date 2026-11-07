"""adapters/inbound — 존 시간표 틱의 타이머 계약.

이 어댑터가 지는 것은 **언제 깨우나** 하나뿐이라, 여기서 재는 것도 그것뿐이다.

1. **경계에 정렬한다.** 전환점은 사람이 적은 벽시계 값이라, 기동 시각 기준으로 세면 전환이
   매번 다른 만큼 늦는다.
2. **경계 정각에 0 을 안 낸다.** 0 을 내면 같은 창을 두 번 보고, 시계가 그 초에 머무는 동안
   루프가 안 쉰다.
3. **한 번 도는 것과 루프가 갈려 있다** — `_tick` 이 타이머 없이 계산 시작 신호 한 통만 넣는다.
   신호는 깨어난 시각이 속한 경계를 든다.
4. **자고 나서 일한다** — 기동하자마자 돌지 않는다. 첫 틱이 다음 경계에 서야 기동 시각이
   발사 시각을 안 흔든다.
5. **한 번이 터져도 루프가 산다.**

여기서 **안 재는 것**: 신호를 받아 무엇을 계산하는가(`test_fan_out_buckets_usecase.py` ·
`test_dispatch_zone_schedule.py`) · 실제 sleep 시간
(테스트가 5분을 기다릴 수는 없어 계산만 잰다).
"""

import asyncio
import logging
from datetime import datetime, timedelta, timezone

import pytest

from app.core.adapters.inbound.zone_schedule_tick import ZoneScheduleTick
from app.core.ports.contracts.schedule_job import ScheduleTriggerJob


TICK_SECONDS = 300
BUCKETS = 3
# 경계에 깨어나도 시계는 그 경계를 조금 넘어 있다.
WOKE_AT = datetime(2026, 8, 24, 22, 5, 0, 400000, tzinfo=timezone.utc)
BOUNDARY = datetime(2026, 8, 24, 22, 5, 0, tzinfo=timezone.utc)


class RecordingJobQueue:
    def __init__(self, *, raises: bool = False):
        self.raises = raises
        self.jobs: list = []

    @property
    def calls(self) -> int:
        return len(self.jobs)

    async def enqueue(self, job) -> None:
        self.jobs.append(job)
        if self.raises:
            raise RuntimeError("신호를 못 넣었다")


def _tick(job_queue=None) -> ZoneScheduleTick:
    return ZoneScheduleTick(job_queue or RecordingJobQueue(), TICK_SECONDS, buckets=BUCKETS)


class TestBoundaryAlignment:
    def test_경계까지_남은_초를_낸다(self):
        now = datetime(2026, 8, 25, 7, 2, 13, tzinfo=timezone.utc)
        assert _tick()._seconds_until_next_boundary(now) == pytest.approx(167.0)

    def test_경계_정각이면_한_주기를_통째로_낸다(self):
        # 0 을 내면 같은 창을 두 번 보고 루프가 안 쉰다.
        now = datetime(2026, 8, 25, 7, 5, 0, tzinfo=timezone.utc)
        assert _tick()._seconds_until_next_boundary(now) == float(TICK_SECONDS)

    def test_남은_시간이_한_주기를_넘지_않는다(self):
        base = datetime(2026, 8, 25, 7, 0, tzinfo=timezone.utc)
        for offset in range(0, TICK_SECONDS, 37):
            waited = _tick()._seconds_until_next_boundary(base + timedelta(seconds=offset))
            assert 0 < waited <= TICK_SECONDS

    def test_기다린_뒤의_시각이_경계에_선다(self):
        # 정렬의 정의 자체다 — 남은 초를 더하면 주기의 배수가 되어야 한다.
        now = datetime(2026, 8, 25, 7, 2, 13, 400000, tzinfo=timezone.utc)
        waited = _tick()._seconds_until_next_boundary(now)
        assert (now.timestamp() + waited) % TICK_SECONDS == pytest.approx(0.0, abs=1e-6)


class TestDelegation:
    @pytest.mark.asyncio
    async def test_한_번_돌면_계산_시작_신호를_한_통_넣는다(self):
        job_queue = RecordingJobQueue()
        await _tick(job_queue)._tick(WOKE_AT)
        assert job_queue.jobs == [ScheduleTriggerJob(tick_at=BOUNDARY, buckets=BUCKETS)]

    @pytest.mark.asyncio
    async def test_신호는_깨어난_시각이_속한_경계를_든다(self):
        # 신호의 시각이 곧 그 틱이다. 깨어난 시각을 그대로 실으면 같은 경계가 매번 다른 틱이 된다.
        job_queue = RecordingJobQueue()
        await _tick(job_queue)._tick(WOKE_AT)
        assert job_queue.jobs[0].tick_at == BOUNDARY

    @pytest.mark.asyncio
    async def test_넣은_신호를_관측_로그에_싣는다(self, caplog):
        with caplog.at_level(logging.INFO):
            await _tick()._tick(WOKE_AT)
        payloads = [r._obs["payload"] for r in caplog.records if hasattr(r, "_obs")]
        assert payloads[-1] == {"tick_at": BOUNDARY.isoformat(), "buckets": BUCKETS}


class TestLoopSurvives:
    @pytest.mark.asyncio
    async def test_한_번이_터져도_다음_경계를_기다린다(self, monkeypatch):
        # sleep 을 가로채 두 번째 깨어남까지만 돌린다 — 틱이 터진 뒤에도 루프가 살아 있어야
        # 그 다음 경계에 다시 돈다. 죽으면 그 매장의 시간표가 통째로 멈춘다.
        usecase = RecordingJobQueue(raises=True)
        slept: list[float] = []

        async def _fake_sleep(seconds: float) -> None:
            slept.append(seconds)
            if len(slept) == 2:
                raise asyncio.CancelledError

        monkeypatch.setattr(asyncio, "sleep", _fake_sleep)
        with pytest.raises(asyncio.CancelledError):
            await _tick(usecase).run()
        assert usecase.calls == 1


class TestSleepsBeforeWorking:
    @pytest.mark.asyncio
    async def test_첫_경계_전에는_신호를_안_넣는다(self, monkeypatch):
        # 기동하자마자 한 번 돌면 발사 시각이 기동 시각에 끌려가, 재기동할 때마다 달라진다.
        # 자고 나서 일해야 틱이 언제나 경계에 선다.
        usecase = RecordingJobQueue()
        calls_at_each_sleep: list[int] = []

        async def _fake_sleep(seconds: float) -> None:
            calls_at_each_sleep.append(usecase.calls)
            if len(calls_at_each_sleep) == 2:
                raise asyncio.CancelledError

        monkeypatch.setattr(asyncio, "sleep", _fake_sleep)
        with pytest.raises(asyncio.CancelledError):
            await _tick(usecase).run()

        # 첫 잠 앞에서 0 — 이 자리가 1 이면 기동 즉시 돈 것이다.
        assert calls_at_each_sleep == [0, 1]


class TestStart:
    """앱 안 틱은 플래그가 켜져 있을 때만 뜬다. 둘 다 돌면 신호가 두 통이고, 둘 다 꺼지면 시간표 명령이 안 나간다."""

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
