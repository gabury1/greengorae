import pytest
from types import SimpleNamespace

from app.core.application.control.scheduled_auto_control_usecase import ScheduledAutoControlUsecase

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
    """run_cycle 호출 인자 기록. fail_on_store_id에 걸리면 raise.

    사이클3 이후 run_cycle 시그니처: run_cycle(store_id, ambient_temperature, *, now).
    now는 기록하지 않음(기존 assertion과 호환 유지).
    """

    def __init__(self, fail_on_store_id=None):
        self.calls = []
        self._fail_on_store_id = fail_on_store_id

    async def run_cycle(self, store_id, ambient_temperature, *, now):
        self.calls.append((store_id, ambient_temperature))
        if store_id == self._fail_on_store_id:
            raise RuntimeError(f"boom {store_id}")
        return SimpleNamespace(status="OK")


def _make(list_uc, auto_uc, ambient=31.0, store_allowlist=None):
    return ScheduledAutoControlUsecase(
        list_stores_usecase=list_uc,
        auto_control_usecase=auto_uc,
        ambient_fallback=ambient,
        store_allowlist=store_allowlist,
    )


async def test_run_all_stores_calls_run_cycle_per_store_in_order():
    summaries = [SimpleNamespace(id="store-1"),
                 SimpleNamespace(id="store-2"),
                 SimpleNamespace(id="store-3")]
    list_uc = FakeListStoresUsecase(summaries)
    auto_uc = FakeAutoControlUsecase()
    usecase = _make(list_uc, auto_uc, ambient=27.5)

    await usecase.run_all_stores()

    assert auto_uc.calls == [
        ("store-1", 27.5),
        ("store-2", 27.5),
        ("store-3", 27.5),
    ]


async def test_run_all_stores_converts_summary_id_to_str():
    summaries = [SimpleNamespace(id=101), SimpleNamespace(id=202)]
    list_uc = FakeListStoresUsecase(summaries)
    auto_uc = FakeAutoControlUsecase()
    usecase = _make(list_uc, auto_uc, ambient=31.0)

    await usecase.run_all_stores()

    assert auto_uc.calls == [("101", 31.0), ("202", 31.0)]


async def test_run_all_stores_isolates_per_store_exception():
    summaries = [SimpleNamespace(id="store-1"),
                 SimpleNamespace(id="store-2"),
                 SimpleNamespace(id="store-3")]
    list_uc = FakeListStoresUsecase(summaries)
    auto_uc = FakeAutoControlUsecase(fail_on_store_id="store-2")
    usecase = _make(list_uc, auto_uc)

    # run_all_stores는 예외를 전파하지 않는다.
    await usecase.run_all_stores()

    # store-2가 터져도 나머지 매장은 계속 호출된다.
    assert [c[0] for c in auto_uc.calls] == ["store-1", "store-2", "store-3"]


async def test_run_all_stores_empty_list_no_calls():
    list_uc = FakeListStoresUsecase([])
    auto_uc = FakeAutoControlUsecase()
    usecase = _make(list_uc, auto_uc)

    await usecase.run_all_stores()

    assert auto_uc.calls == []


async def test_run_all_stores_swallows_list_usecase_exception():
    list_uc = FakeListStoresUsecase([], raise_exc=RuntimeError("list boom"))
    auto_uc = FakeAutoControlUsecase()
    usecase = _make(list_uc, auto_uc)

    # 목록 조회가 터져도 run_all_stores는 삼키고 리턴한다.
    await usecase.run_all_stores()

    assert list_uc.calls == 1
    assert auto_uc.calls == []


async def test_run_all_stores_survives_none_summaries():
    # execute()가 None을 반환하면 for 순회에서 TypeError가 나지만,
    # 외측 try가 잡아 run_all_stores는 예외를 전파하지 않는다(데몬은 안 죽는다).
    list_uc = FakeListStoresUsecase(None)
    auto_uc = FakeAutoControlUsecase()
    usecase = _make(list_uc, auto_uc)

    await usecase.run_all_stores()

    assert auto_uc.calls == []


class _BrokenSummary:
    """.id 접근 시 항상 raise하는 깨진 summary."""

    @property
    def id(self):
        raise ValueError("broken id")


async def test_run_all_stores_survives_broken_summary_id():
    # 정상 매장(store-1) 먼저, 그다음 깨진 summary를 섞는다.
    summaries = [SimpleNamespace(id="store-1"),
                 _BrokenSummary(),
                 SimpleNamespace(id="store-3")]
    list_uc = FakeListStoresUsecase(summaries)
    auto_uc = FakeAutoControlUsecase()
    usecase = _make(list_uc, auto_uc)

    # 깨진 summary가 섞여도 run_all_stores는 예외를 밖으로 던지지 않는다.
    await usecase.run_all_stores()

    # 정상 매장(store-1)은 최소 1개 호출됐다.
    # _BrokenSummary는 내측 except의 summary.id 로깅에서 또 raise→외측 try가 잡음.
    # 그래서 그 이후(store-3)는 호출 안 될 수 있음(기존 _control_loop과 동일한 동작).
    assert "store-1" in [c[0] for c in auto_uc.calls]


# ─── TG-156: 파일럿 제어 게이트 (store allowlist) ───────────────────────────
# main.py 주석 "머지+서버기동 즉시 전매장 제어 시작 (파일럿 게이트 필요 지점)" 실현.
# allowlist가 비어있으면 전매장(현 동작 유지, 무회귀). 설정 시 그 매장만 제어.


async def test_allowlist_none_controls_all_stores():
    # 게이트 미설정(None) → 기존 동작: 전매장 제어.
    summaries = [SimpleNamespace(id="store-1"),
                 SimpleNamespace(id="store-2"),
                 SimpleNamespace(id="store-3")]
    list_uc = FakeListStoresUsecase(summaries)
    auto_uc = FakeAutoControlUsecase()
    usecase = _make(list_uc, auto_uc, store_allowlist=None)

    await usecase.run_all_stores()

    assert [c[0] for c in auto_uc.calls] == ["store-1", "store-2", "store-3"]


async def test_allowlist_empty_controls_all_stores():
    # 빈 리스트도 게이트 미설정으로 취급 → 전매장 제어(무회귀).
    summaries = [SimpleNamespace(id="store-1"), SimpleNamespace(id="store-2")]
    list_uc = FakeListStoresUsecase(summaries)
    auto_uc = FakeAutoControlUsecase()
    usecase = _make(list_uc, auto_uc, store_allowlist=[])

    await usecase.run_all_stores()

    assert [c[0] for c in auto_uc.calls] == ["store-1", "store-2"]


async def test_allowlist_filters_to_listed_stores_only():
    # allowlist에 있는 매장만 run_cycle 호출.
    summaries = [SimpleNamespace(id="store-1"),
                 SimpleNamespace(id="store-2"),
                 SimpleNamespace(id="store-3")]
    list_uc = FakeListStoresUsecase(summaries)
    auto_uc = FakeAutoControlUsecase()
    usecase = _make(list_uc, auto_uc, store_allowlist=["store-2"])

    await usecase.run_all_stores()

    assert [c[0] for c in auto_uc.calls] == ["store-2"]


async def test_allowlist_str_normalizes_summary_id():
    # summary.id가 비-str(int/UUID)이어도 str 비교로 매칭.
    summaries = [SimpleNamespace(id=101), SimpleNamespace(id=202)]
    list_uc = FakeListStoresUsecase(summaries)
    auto_uc = FakeAutoControlUsecase()
    usecase = _make(list_uc, auto_uc, store_allowlist=["202"])

    await usecase.run_all_stores()

    assert [c[0] for c in auto_uc.calls] == ["202"]


async def test_allowlist_unknown_id_controls_nothing():
    # allowlist에 매칭되는 매장이 없으면 아무 매장도 제어하지 않는다.
    summaries = [SimpleNamespace(id="store-1"), SimpleNamespace(id="store-2")]
    list_uc = FakeListStoresUsecase(summaries)
    auto_uc = FakeAutoControlUsecase()
    usecase = _make(list_uc, auto_uc, store_allowlist=["nope"])

    await usecase.run_all_stores()

    assert auto_uc.calls == []
