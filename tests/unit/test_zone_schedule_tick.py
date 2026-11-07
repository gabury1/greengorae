"""adapters/inbound — 존 시간표 틱의 타이머 계약.

이 어댑터가 지는 것은 **언제 깨우나** 하나뿐이라, 여기서 재는 것도 그것뿐이다.

1. **경계에 정렬한다.** 전환점은 사람이 적은 벽시계 값이라, 기동 시각 기준으로 세면 전환이
   매번 다른 만큼 늦는다.
2. **경계 정각에 0 을 안 낸다.** 0 을 내면 같은 창을 두 번 보고, 시계가 그 초에 머무는 동안
   루프가 안 쉰다.
3. **한 번 도는 것과 루프가 갈려 있다** — `_tick` 이 타이머 없이 위임만 한다.
4. **자고 나서 일한다** — 기동하자마자 돌지 않는다. 첫 틱이 다음 경계에 서야 기동 시각이
   발사 시각을 안 흔든다.
5. **한 번이 터져도 루프가 산다.**

여기서 **안 재는 것**: 무엇을 쏘는가(`test_dispatch_zone_schedule.py`) · 실제 sleep 시간
(테스트가 5분을 기다릴 수는 없어 계산만 잰다).
"""

import asyncio
import logging
from datetime import datetime, timedelta, timezone

import pytest

from app.core.adapters.inbound.zone_schedule_tick import ZoneScheduleTick
from app.core.application.control.dispatch_zone_schedule_usecase import (
    ZoneScheduleDispatchResult,
)


TICK_SECONDS = 300
TICK_AT = datetime(2026, 8, 25, 7, 5, 3, tzinfo=timezone(timedelta(hours=9)))


def _result() -> ZoneScheduleDispatchResult:
    return ZoneScheduleDispatchResult(
        tick_at=TICK_AT,
        zones_examined=1,
        zones_dispatched=1,
        zones_skipped_manual=0,
        # 0이 아닌 값을 먹여 이 칸이 로그 payload 로 실제로 실리는지 잰다.
        stores_skipped_closed=3,
        # 0이 아닌 값을 먹인다 — 기본값(옛 `= 0`)이 있던 시절에는 이 칸을 안 채워도 통과했고,
        # 그래서 이 칸이 로그 payload 로 실제로 실리는지를 못 잤다(2번 검수).
        rule_no_reading=2,
        commands_recorded=1,
        commands_requeued=0,
        commands_skipped_existing=0,
        commands_record_failed=0,
        aircons_unreachable=0,
    )


class RecordingUsecase:
    def __init__(self, *, raises: bool = False):
        self.raises = raises
        self.calls = 0

    async def execute(self) -> ZoneScheduleDispatchResult:
        self.calls += 1
        if self.raises:
            raise RuntimeError("틱이 통째로 터졌다")
        return _result()


def _tick(usecase=None) -> ZoneScheduleTick:
    return ZoneScheduleTick(usecase or RecordingUsecase(), TICK_SECONDS)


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
    async def test_한_번_돌면_유즈케이스를_한_번_부른다(self):
        usecase = RecordingUsecase()
        await _tick(usecase)._tick()
        assert usecase.calls == 1

    @pytest.mark.asyncio
    async def test_결과를_관측_로그에_싣는다(self, caplog):
        with caplog.at_level(logging.INFO):
            await _tick()._tick()
        payloads = [r._obs["payload"] for r in caplog.records if hasattr(r, "_obs")]
        assert payloads[-1]["commands_recorded"] == 1
        assert payloads[-1]["tick_at"] == TICK_AT.isoformat()
        # `rule_no_reading` 을 지키는 그물 — 기본값이 없어진 뒤에도 이 칸이 실제로 로그
        # payload 까지 실리는지 잰다(2번 검수, `_result()` 의 NOTE).
        assert payloads[-1]["rule_no_reading"] == 2
        assert payloads[-1]["stores_skipped_closed"] == 3


class TestLoopSurvives:
    @pytest.mark.asyncio
    async def test_한_번이_터져도_다음_경계를_기다린다(self, monkeypatch):
        # sleep 을 가로채 두 번째 깨어남까지만 돌린다 — 틱이 터진 뒤에도 루프가 살아 있어야
        # 그 다음 경계에 다시 돈다. 죽으면 그 매장의 시간표가 통째로 멈춘다.
        usecase = RecordingUsecase(raises=True)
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
    async def test_첫_경계_전에는_유즈케이스를_안_부른다(self, monkeypatch):
        # 기동하자마자 한 번 돌면 발사 시각이 기동 시각에 끌려가, 재기동할 때마다 달라진다.
        # 자고 나서 일해야 틱이 언제나 경계에 선다.
        usecase = RecordingUsecase()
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
