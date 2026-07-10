import pytest

from app.core.adapters.inbound.control_scheduler import ControlScheduler

pytestmark = pytest.mark.asyncio


class FakeScheduledAutoControlUsecase:
    """run_all_stores 호출수 기록. 오케스트레이션은 이 fake로 대체한다."""

    def __init__(self):
        self.calls = 0

    async def run_all_stores(self):
        self.calls += 1


class _StopLoop(Exception):
    """run()의 무한루프를 탈출시키기 위한 sentinel."""


async def test_run_calls_run_all_stores_then_sleeps(monkeypatch):
    # run()이 sleep-first가 아니라 run_all_stores-first임을 가드한다.
    import app.core.adapters.inbound.control_scheduler as mod

    async def fake_sleep(_seconds):
        raise _StopLoop()

    monkeypatch.setattr(mod.asyncio, "sleep", fake_sleep)

    usecase = FakeScheduledAutoControlUsecase()
    scheduler = ControlScheduler(usecase=usecase, interval_seconds=300)

    with pytest.raises(_StopLoop):
        await scheduler.run()

    # run_all_stores가 sleep보다 먼저 1번 실행됐다.
    assert usecase.calls == 1


class TestBoundaryAlignment:
    """5분 경계 정렬 — 다음 tick이 interval 배수 시각(:00/:05/:10…)에 오도록 sleep 계산."""

    def test_seconds_until_next_boundary(self):
        from datetime import datetime, timezone
        from app.core.adapters.inbound.control_scheduler import seconds_until_next_boundary

        t = datetime(2026, 7, 10, 12, 3, 20, tzinfo=timezone.utc)  # 12:03:20
        assert seconds_until_next_boundary(t, 300) == 100  # → 12:05:00

        exact = datetime(2026, 7, 10, 12, 5, 0, tzinfo=timezone.utc)
        assert seconds_until_next_boundary(exact, 300) == 300  # 경계 정각이면 다음 경계

        t2 = datetime(2026, 7, 10, 12, 59, 59, tzinfo=timezone.utc)
        assert seconds_until_next_boundary(t2, 300) == 1
