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
