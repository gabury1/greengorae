import pytest
from types import SimpleNamespace

from app.core.adapters.inbound.control_scheduler import ControlScheduler

pytestmark = pytest.mark.asyncio


class FakeListStoresUsecase:
    """execute() → 미리 준 summary 리스트 반환. raise 옵션 지원."""

    def __init__(self, summaries, raise_exc=None):
        self._summaries = summaries
        self._raise_exc = raise_exc
        self.calls = 0

    def execute(self):
        self.calls += 1
        if self._raise_exc is not None:
            raise self._raise_exc
        return self._summaries


class FakeAutoControlUsecase:
    """run_cycle 호출 인자 기록. fail_on_store_id에 걸리면 raise."""

    def __init__(self, fail_on_store_id=None):
        self.calls = []
        self._fail_on_store_id = fail_on_store_id

    async def run_cycle(self, store_id, ambient_temperature):
        self.calls.append((store_id, ambient_temperature))
        if store_id == self._fail_on_store_id:
            raise RuntimeError(f"boom {store_id}")
        return SimpleNamespace(status="OK")


def _make(list_uc, auto_uc, ambient=31.0):
    return ControlScheduler(
        list_stores_usecase=list_uc,
        auto_control_usecase=auto_uc,
        interval_seconds=300,
        ambient_fallback=ambient,
    )


async def test_run_once_calls_run_cycle_per_store_in_order():
    summaries = [SimpleNamespace(id="store-1"),
                 SimpleNamespace(id="store-2"),
                 SimpleNamespace(id="store-3")]
    list_uc = FakeListStoresUsecase(summaries)
    auto_uc = FakeAutoControlUsecase()
    scheduler = _make(list_uc, auto_uc, ambient=27.5)

    await scheduler.run_once()

    assert auto_uc.calls == [
        ("store-1", 27.5),
        ("store-2", 27.5),
        ("store-3", 27.5),
    ]


async def test_run_once_converts_summary_id_to_str():
    summaries = [SimpleNamespace(id=101), SimpleNamespace(id=202)]
    list_uc = FakeListStoresUsecase(summaries)
    auto_uc = FakeAutoControlUsecase()
    scheduler = _make(list_uc, auto_uc, ambient=31.0)

    await scheduler.run_once()

    assert auto_uc.calls == [("101", 31.0), ("202", 31.0)]


async def test_run_once_isolates_per_store_exception():
    summaries = [SimpleNamespace(id="store-1"),
                 SimpleNamespace(id="store-2"),
                 SimpleNamespace(id="store-3")]
    list_uc = FakeListStoresUsecase(summaries)
    auto_uc = FakeAutoControlUsecase(fail_on_store_id="store-2")
    scheduler = _make(list_uc, auto_uc)

    # run_once는 예외를 전파하지 않는다.
    await scheduler.run_once()

    # store-2가 터져도 나머지 매장은 계속 호출된다.
    assert [c[0] for c in auto_uc.calls] == ["store-1", "store-2", "store-3"]


async def test_run_once_empty_list_no_calls():
    list_uc = FakeListStoresUsecase([])
    auto_uc = FakeAutoControlUsecase()
    scheduler = _make(list_uc, auto_uc)

    await scheduler.run_once()

    assert auto_uc.calls == []


async def test_run_once_swallows_list_usecase_exception():
    list_uc = FakeListStoresUsecase([], raise_exc=RuntimeError("list boom"))
    auto_uc = FakeAutoControlUsecase()
    scheduler = _make(list_uc, auto_uc)

    # 목록 조회가 터져도 run_once는 삼키고 리턴한다.
    await scheduler.run_once()

    assert list_uc.calls == 1
    assert auto_uc.calls == []


async def test_run_once_survives_none_summaries():
    # execute()가 None을 반환하면 for 순회에서 TypeError가 나지만,
    # 외측 try가 잡아 run_once는 예외를 전파하지 않는다(데몬은 안 죽는다).
    list_uc = FakeListStoresUsecase(None)
    auto_uc = FakeAutoControlUsecase()
    scheduler = _make(list_uc, auto_uc)

    await scheduler.run_once()

    assert auto_uc.calls == []


class _BrokenSummary:
    """.id 접근 시 항상 raise하는 깨진 summary."""

    @property
    def id(self):
        raise ValueError("broken id")


async def test_run_once_survives_broken_summary_id():
    # 정상 매장(store-1) 먼저, 그다음 깨진 summary를 섞는다.
    summaries = [SimpleNamespace(id="store-1"),
                 _BrokenSummary(),
                 SimpleNamespace(id="store-3")]
    list_uc = FakeListStoresUsecase(summaries)
    auto_uc = FakeAutoControlUsecase()
    scheduler = _make(list_uc, auto_uc)

    # 깨진 summary가 섞여도 run_once는 예외를 밖으로 던지지 않는다.
    await scheduler.run_once()

    # 정상 매장(store-1)은 최소 1개 호출됐다.
    # _BrokenSummary는 내측 except의 summary.id 로깅에서 또 raise→외측 try가 잡음.
    # 그래서 그 이후(store-3)는 호출 안 될 수 있음(기존 _control_loop과 동일한 동작).
    assert "store-1" in [c[0] for c in auto_uc.calls]


class _StopLoop(Exception):
    """run()의 무한루프를 탈출시키기 위한 sentinel."""


async def test_run_calls_run_once_then_sleeps(monkeypatch):
    # run()이 sleep-first가 아니라 run_once-first임을 가드한다.
    import app.core.adapters.inbound.control_scheduler as mod

    async def fake_sleep(_seconds):
        raise _StopLoop()

    monkeypatch.setattr(mod.asyncio, "sleep", fake_sleep)

    list_uc = FakeListStoresUsecase([])  # 빈 목록이라도 execute()는 호출된다.
    auto_uc = FakeAutoControlUsecase()
    scheduler = _make(list_uc, auto_uc)

    with pytest.raises(_StopLoop):
        await scheduler.run()

    # run_once가 sleep보다 먼저 1번 실행됐다(list_uc.execute 호출수로 입증).
    assert list_uc.calls == 1
