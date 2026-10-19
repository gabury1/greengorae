"""OpenTelemetry 트레이스 계측 — 켜고 끄는 스위치와, 부하시험이 기대는 asyncio 이름 매칭."""

import asyncio
import subprocess
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from opentelemetry.instrumentation.asyncio import AsyncioInstrumentor
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind
from sqlalchemy import create_engine, text

from app.common.config import Settings
from app.common.tracing import setup_tracing
from app.core.domain.services.device.command_service import CommandService
from app.core.domain.services.device.report_service import ReportService

REPO_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def traced():
    """켜진 계측을 세우고, 테스트가 끝나면 걷는다 — 계측은 프로세스 전역을 갈아 끼운다."""
    handles = []

    def _setup(app, engine):
        exporter = InMemorySpanExporter()
        handle = setup_tracing(Settings(tracing_enabled=True), app, engine, span_exporter=exporter)
        handles.append(handle)
        return handle, exporter

    yield _setup
    for handle in handles:
        if handle is not None:
            handle.shutdown()


def _finished(handle, exporter):
    if handle is not None:
        handle.provider.force_flush()
    return exporter.get_finished_spans()


def _select_one(engine) -> None:
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))


def test_disabled_attaches_no_instrumentation_and_emits_no_span():
    app = FastAPI()

    @app.get("/ping")
    def ping():
        return {"ok": True}

    engine = create_engine("sqlite://")
    exporter = InMemorySpanExporter()

    handle = setup_tracing(Settings(tracing_enabled=False), app, engine, span_exporter=exporter)

    assert handle is None
    assert not getattr(app, "_is_instrumented_by_opentelemetry", False)
    assert not hasattr(asyncio.to_thread, "__wrapped__")
    assert not AsyncioInstrumentor().is_instrumented_by_opentelemetry
    assert not HTTPXClientInstrumentor().is_instrumented_by_opentelemetry
    assert not SQLAlchemyInstrumentor().is_instrumented_by_opentelemetry
    with TestClient(app) as client:
        assert client.get("/ping").status_code == 200
    _select_one(engine)
    assert exporter.get_finished_spans() == ()


def test_disabled_app_import_does_not_load_opentelemetry():
    # 같은 프로세스의 다른 테스트가 이미 opentelemetry 를 올렸을 수 있어 새 인터프리터로 본다.
    code = (
        "import sys, app.main\n"
        "loaded = sorted(m for m in sys.modules if m.startswith('opentelemetry'))\n"
        "print(loaded)\n"
        "sys.exit(1 if loaded else 0)\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        env={"PATH": "", "TEMPIO_TRACING_ENABLED": "false"},
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_enabled_http_request_makes_one_server_span():
    # lifespan 안에서 켠다 — main 과 같은 자리다. 그때는 미들웨어 스택이 이미 만들어져 있다.
    engine = create_engine("sqlite://")
    exporter = InMemorySpanExporter()
    handles = []

    @asynccontextmanager
    async def lifespan(app):
        handle = setup_tracing(Settings(tracing_enabled=True), app, engine, span_exporter=exporter)
        handles.append(handle)
        try:
            yield
        finally:
            if handle is not None:
                handle.shutdown()

    app = FastAPI(lifespan=lifespan)

    @app.get("/ping")
    def ping():
        return {"ok": True}

    with TestClient(app) as client:
        assert client.get("/ping").status_code == 200

    server_spans = [s for s in exporter.get_finished_spans() if s.kind is SpanKind.SERVER]
    assert [s.name for s in server_spans] == ["GET /ping"]


def test_asyncio_traces_coroutine_named_tick_when_scheduled_as_task(traced, monkeypatch):
    monkeypatch.setenv("OTEL_PYTHON_ASYNCIO_COROUTINE_NAMES_TO_TRACE", "_tick")
    engine = create_engine("sqlite://")
    handle, exporter = traced(FastAPI(), engine)

    class Tick:
        async def _tick(self) -> None:
            _select_one(engine)

    async def main() -> None:
        await asyncio.create_task(Tick()._tick())

    asyncio.run(main())

    names = [s.name for s in _finished(handle, exporter)]
    assert "asyncio coro-_tick" in names
    assert "SELECT" in names


@pytest.mark.xfail(
    strict=True,
    reason="asyncio 계측은 코루틴 스팬을 start_span 으로만 열고 현재 컨텍스트로 세우지 않는다 "
    "— 안에서 낸 SQL 스팬은 부모 없이 따로 뜬다",
)
def test_sql_inside_traced_tick_is_child_span(traced, monkeypatch):
    monkeypatch.setenv("OTEL_PYTHON_ASYNCIO_COROUTINE_NAMES_TO_TRACE", "_tick")
    engine = create_engine("sqlite://")
    handle, exporter = traced(FastAPI(), engine)

    class Tick:
        async def _tick(self) -> None:
            _select_one(engine)

    async def main() -> None:
        await asyncio.create_task(Tick()._tick())

    asyncio.run(main())

    spans = {s.name: s for s in _finished(handle, exporter)}
    tick = spans["asyncio coro-_tick"]
    select = spans["SELECT"]
    assert select.parent is not None
    assert select.parent.span_id == tick.context.span_id


def test_asyncio_does_not_trace_tick_awaited_directly(traced, monkeypatch):
    # `ZoneScheduleTick.run` 은 `_tick` 을 태스크로 띄우지 않고 바로 await 한다.
    # asyncio 계측은 create_task·gather·wait_for 같은 진입점만 감싸므로 이 경로는 안 잡힌다.
    monkeypatch.setenv("OTEL_PYTHON_ASYNCIO_COROUTINE_NAMES_TO_TRACE", "_tick")
    engine = create_engine("sqlite://")
    handle, exporter = traced(FastAPI(), engine)

    class Tick:
        async def run_once(self) -> None:
            await self._tick()

        async def _tick(self) -> None:
            _select_one(engine)

    asyncio.run(Tick().run_once())

    names = [s.name for s in _finished(handle, exporter)]
    assert "asyncio coro-_tick" not in names
    assert "SELECT" in names


def test_to_thread_matches_bound_method_by_its_name(traced, monkeypatch):
    # 계측은 `func.__name__` 으로 비교한다. bound method 의 `__name__` 은 메서드 이름 그대로다.
    monkeypatch.setenv("OTEL_PYTHON_ASYNCIO_TO_THREAD_FUNCTION_NAMES_TO_TRACE", "process_report,process_ack")
    handle, exporter = traced(FastAPI(), create_engine("sqlite://"))

    class FakeReportService:
        def process_report(self, report):
            return report

    service = FakeReportService()
    assert asyncio.run(asyncio.to_thread(service.process_report, "r")) == "r"

    names = [s.name for s in _finished(handle, exporter)]
    assert names == ["asyncio to_thread-process_report"]
    # 환경변수에 적는 이름이 실제 콜백 이름과 같아야 한다 — 이름이 바뀌면 여기서 깨진다.
    assert ReportService.process_report.__name__ == "process_report"
    assert CommandService.process_ack.__name__ == "process_ack"
