"""OpenTelemetry 트레이스 계측 — 켜고 끄는 스위치, 그리고 틱·MQTT 수신의 손 스팬."""

import asyncio
import json
import subprocess
import sys
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind
from sqlalchemy import create_engine, event, text

from app.common import tracing
from app.common.config import Settings
from app.common.tracing import setup_tracing, span
from app.core.adapters.inbound.mqtt_subscriber import MqttSubscriber
from app.core.adapters.inbound.zone_schedule_tick import ZoneScheduleTick

REPO_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def traced(monkeypatch):
    """켜진 계측을 세우고, 테스트가 끝나면 걷는다 — 계측은 프로세스 전역을 갈아 끼운다.

    루트 비율을 1 로 둬 모든 스팬을 남긴다. 비율을 보는 테스트는 부르기 전에 덮어쓴다.
    """
    monkeypatch.setenv("OTEL_TRACES_SAMPLER_ARG", "1")
    handles = []

    def _setup(engine, app=None):
        exporter = InMemorySpanExporter()
        handle = setup_tracing(
            Settings(tracing_enabled=True), app or FastAPI(), engine, span_exporter=exporter
        )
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


def _db_listeners_attached(engine) -> bool:
    return event.contains(engine, "before_cursor_execute", tracing._before_cursor_execute) or event.contains(
        engine, "after_cursor_execute", tracing._after_cursor_execute
    )


TICK_AT = datetime(2026, 8, 25, 7, 5, tzinfo=UTC)


def _message(payload: dict) -> SimpleNamespace:
    """aiomqtt 메시지 대역 — subscriber 는 .topic 과 .payload 만 쓴다."""
    return SimpleNamespace(topic="tempio/aabbccddee01/report", payload=json.dumps(payload).encode())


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
    assert not HTTPXClientInstrumentor().is_instrumented_by_opentelemetry
    assert not SQLAlchemyInstrumentor().is_instrumented_by_opentelemetry
    assert not _db_listeners_attached(engine)
    with TestClient(app) as client:
        assert client.get("/ping").status_code == 200
    _select_one(engine)
    with span("anything", {"k": "v"}, count_queries=True) as current:
        current.set_attribute("k2", "v2")
        _select_one(engine)
    assert exporter.get_finished_spans() == ()


def test_disabled_app_and_hand_spans_do_not_load_opentelemetry():
    # 같은 프로세스의 다른 테스트가 이미 opentelemetry 를 올렸을 수 있어 새 인터프리터로 본다.
    # app.main 은 컨테이너를 거쳐 틱·MQTT 어댑터까지 import 한다.
    code = (
        "import sys, app.main\n"
        "from app.common.tracing import span\n"
        "with span('mqtt.receive', {'k': 'v'}) as s:\n"
        "    s.set_attribute('k2', 'v2')\n"
        "with span('zone_schedule_tick', count_queries=True) as s:\n"
        "    s.set_attribute('k2', 'v2')\n"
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


def test_enabled_http_request_makes_one_server_span(monkeypatch):
    # lifespan 안에서 켠다 — main 과 같은 자리다. 그때는 미들웨어 스택이 이미 만들어져 있다.
    monkeypatch.setenv("OTEL_TRACES_SAMPLER_ARG", "1")
    engine = create_engine("sqlite://")
    exporter = InMemorySpanExporter()

    @asynccontextmanager
    async def lifespan(app):
        handle = setup_tracing(Settings(tracing_enabled=True), app, engine, span_exporter=exporter)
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


def test_tick_runs_its_sql_under_zone_schedule_tick_span(traced):
    engine = create_engine("sqlite://")
    handle, exporter = traced(engine)

    class QueryingJobQueue:
        # 앱 안 작업 큐는 신호를 받은 그 자리에서 펼치기 · 버킷 계산을 끝까지 돌린다.
        async def enqueue(self, job) -> None:
            _select_one(engine)

    asyncio.run(ZoneScheduleTick(QueryingJobQueue(), 300, buckets=1)._tick(TICK_AT))

    spans = {s.name: s for s in _finished(handle, exporter)}
    tick = spans["zone_schedule_tick"]
    assert tick.parent is None
    assert spans["SELECT"].parent.span_id == tick.context.span_id


@pytest.mark.parametrize(
    ("payload", "register", "expected_attributes"),
    [
        (
            {"node_id": "aa:bb:cc:dd:ee:11", "node_type": "sensor", "temperature": 25.0},
            lambda sub, run_sql: sub.on_report(lambda report: run_sql()),
            {"tempio.mqtt.message_type": "report"},
        ),
        (
            {"type": "cmd_ack", "cmd_id": 7, "success": True},
            lambda sub, run_sql: sub.on_ack(lambda hub_id, cmd_id, success: run_sql()),
            {"tempio.mqtt.message_type": "cmd_ack"},
        ),
        (
            {"type": "hub_status"},
            lambda sub, run_sql: sub.on_hub_status(lambda hub_id: run_sql()),
            {"tempio.mqtt.message_type": "hub_status"},
        ),
        (
            {"type": "hub_status", "whitelist": {"revision": 1}},
            lambda sub, run_sql: sub.on_hub_whitelist_report(lambda hub_id, report, at: run_sql()),
            {"tempio.mqtt.message_type": "hub_status", "tempio.mqtt.whitelist": True},
        ),
    ],
    ids=["report", "cmd_ack", "hub_status", "whitelist"],
)
def test_mqtt_message_runs_callback_sql_under_receive_span(traced, payload, register, expected_attributes):
    # 콜백은 asyncio.to_thread 로 워커 스레드에서 돈다 — contextvars 가 복사돼 부모가 이어져야 한다.
    engine = create_engine("sqlite://")
    handle, exporter = traced(engine)
    sub = MqttSubscriber()
    register(sub, lambda: _select_one(engine))

    asyncio.run(sub._handle_message(_message(payload)))

    spans = {s.name: s for s in _finished(handle, exporter)}
    receive = spans["mqtt.receive"]
    assert receive.parent is None
    assert spans["SELECT"].parent.span_id == receive.context.span_id
    for key, value in expected_attributes.items():
        assert receive.attributes[key] == value
    assert receive.attributes["messaging.system"] == "mqtt"
    assert receive.attributes["messaging.destination.name"] == "tempio/aabbccddee01/report"


def test_mqtt_receive_span_records_absorbed_error_type(traced):
    # 메시지 한 건의 실패는 subscriber 가 흡수한다(루프 보호) — 스팬에는 실패가 남아야 한다.
    handle, exporter = traced(create_engine("sqlite://"))
    sub = MqttSubscriber()

    asyncio.run(sub._handle_message(SimpleNamespace(topic="tempio/aabbccddee01/report", payload=b"{")))

    (receive,) = [s for s in _finished(handle, exporter) if s.name == "mqtt.receive"]
    assert receive.attributes["error.type"] == "JSONDecodeError"


def test_tick_span_sums_query_count_and_db_time_across_worker_threads(traced):
    # 틱 안의 SQL 은 이벤트 루프와 to_thread 워커 양쪽에서 돈다 — 둘 다 같은 틱에 더해져야 한다.
    # 틱 밖의 SQL(앞뒤·MQTT 수신)은 세지 않는다.
    engine = create_engine("sqlite://")
    handle, exporter = traced(engine)

    class QueryingJobQueue:
        async def enqueue(self, job) -> None:
            _select_one(engine)
            await asyncio.gather(
                asyncio.to_thread(_select_one, engine), asyncio.to_thread(_select_one, engine)
            )

    _select_one(engine)
    asyncio.run(ZoneScheduleTick(QueryingJobQueue(), 300, buckets=1)._tick(TICK_AT))
    sub = MqttSubscriber()
    sub.on_hub_status(lambda hub_id: _select_one(engine))
    asyncio.run(sub._handle_message(_message({"type": "hub_status"})))

    spans = _finished(handle, exporter)
    (tick,) = [s for s in spans if s.name == "zone_schedule_tick"]
    tick_sql = [
        s for s in spans if s.name == "SELECT" and s.parent and s.parent.span_id == tick.context.span_id
    ]
    assert len(tick_sql) == 3
    assert tick.attributes["tempio.db.query_count"] == 3
    duration_ms = tick.attributes["tempio.db.duration_ms"]
    assert 0 < duration_ms <= (tick.end_time - tick.start_time) / 1e6
    (receive,) = [s for s in spans if s.name == "mqtt.receive"]
    assert "tempio.db.query_count" not in receive.attributes


def test_tick_span_without_sql_records_zero(traced):
    handle, exporter = traced(create_engine("sqlite://"))

    class QuietJobQueue:
        async def enqueue(self, job) -> None:
            pass

    asyncio.run(ZoneScheduleTick(QuietJobQueue(), 300, buckets=1)._tick(TICK_AT))

    (tick,) = [s for s in _finished(handle, exporter) if s.name == "zone_schedule_tick"]
    assert tick.attributes["tempio.db.query_count"] == 0
    assert tick.attributes["tempio.db.duration_ms"] == 0.0


def test_failed_tick_still_records_db_summary(traced):
    # 실패한 틱이야말로 DB 에서 얼마를 썼는지 봐야 한다 — 예외로 빠져나가도 속성은 남는다.
    engine = create_engine("sqlite://")
    handle, exporter = traced(engine)

    class FailingJobQueue:
        async def enqueue(self, job) -> None:
            await asyncio.to_thread(_select_one, engine)
            raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        asyncio.run(ZoneScheduleTick(FailingJobQueue(), 300, buckets=1)._tick(TICK_AT))

    (tick,) = [s for s in _finished(handle, exporter) if s.name == "zone_schedule_tick"]
    assert tick.attributes["tempio.db.query_count"] == 1
    assert tick.attributes["tempio.db.duration_ms"] > 0


def test_shutdown_detaches_db_listeners(traced):
    engine = create_engine("sqlite://")
    handle, _ = traced(engine)
    assert _db_listeners_attached(engine)

    handle.shutdown()

    assert not _db_listeners_attached(engine)


def test_sampler_keeps_every_tick_and_samples_other_roots_by_ratio(traced, monkeypatch):
    # 비율 0 이면 틱만 남는다. 자식은 부모를 따라 틱의 SQL 은 남고 수신·요청의 SQL 은 버려진다.
    # 샘플러는 코드가 정한다 — SDK 의 OTEL_TRACES_SAMPLER 는 읽지 않는다.
    monkeypatch.setenv("OTEL_TRACES_SAMPLER_ARG", "0")
    monkeypatch.setenv("OTEL_TRACES_SAMPLER", "always_off")
    engine = create_engine("sqlite://")
    app = FastAPI()

    @app.get("/ping")
    def ping():
        _select_one(engine)
        return {"ok": True}

    handle, exporter = traced(engine, app)

    class QueryingJobQueue:
        async def enqueue(self, job) -> None:
            await asyncio.to_thread(_select_one, engine)

    asyncio.run(ZoneScheduleTick(QueryingJobQueue(), 300, buckets=1)._tick(TICK_AT))
    sub = MqttSubscriber()
    sub.on_hub_status(lambda hub_id: _select_one(engine))
    asyncio.run(sub._handle_message(_message({"type": "hub_status"})))
    with TestClient(app) as client:
        assert client.get("/ping").status_code == 200

    # 첫 연결을 여는 `connect` 스팬도 틱 안에서 났으면 틱의 자식으로 남는다 — 트레이스로 본다.
    spans = _finished(handle, exporter)
    (tick,) = [s for s in spans if s.name == "zone_schedule_tick"]
    assert {s.context.trace_id for s in spans} == {tick.context.trace_id}
    assert [s.name for s in spans].count("SELECT") == 1


@pytest.mark.parametrize(
    "ratio_env", [None, "", "abc", "1.5", "-0.1"], ids=["unset", "empty", "text", "over", "under"]
)
def test_sampler_ratio_defaults_to_one_percent(traced, monkeypatch, ratio_env):
    if ratio_env is None:
        monkeypatch.delenv("OTEL_TRACES_SAMPLER_ARG", raising=False)
    else:
        monkeypatch.setenv("OTEL_TRACES_SAMPLER_ARG", ratio_env)

    handle, _ = traced(create_engine("sqlite://"))

    assert "TraceIdRatioBased{0.01}" in handle.provider.sampler.get_description()


def test_sampler_ratio_reads_env(traced, monkeypatch):
    monkeypatch.setenv("OTEL_TRACES_SAMPLER_ARG", "0.25")

    handle, _ = traced(create_engine("sqlite://"))

    description = handle.provider.sampler.get_description()
    assert description.startswith("ParentBased{")
    assert "TraceIdRatioBased{0.25}" in description


# --- 저장 워커 · 람다 — 앱 없이 켠다 ---


def _process_tracing(monkeypatch, ratio="1"):
    """앱 · 엔진 없이 프로세스 계측을 켠다(저장 워커 · 람다가 쓰는 방식). 걷는 일은 부른 쪽이 한다."""
    monkeypatch.setenv("OTEL_TRACES_SAMPLER_ARG", ratio)
    exporter = InMemorySpanExporter()
    handle = setup_tracing(Settings(tracing_enabled=True), span_exporter=exporter)
    return handle, exporter


def test_process_tracing_needs_no_app_and_instruments_engines_on_request(monkeypatch):
    handle, exporter = _process_tracing(monkeypatch)
    engine = create_engine("sqlite://")
    try:
        tracing.instrument_engine(engine)
        with span("root", count_queries=True):
            _select_one(engine)
        tracing.flush()
        spans = {s.name: s for s in exporter.get_finished_spans()}
        assert spans["SELECT"].parent.span_id == spans["root"].context.span_id
        assert spans["root"].attributes["tempio.db.query_count"] == 1
    finally:
        handle.shutdown()
    assert not _db_listeners_attached(engine)


def test_disabled_process_tracing_does_nothing():
    engine = create_engine("sqlite://")

    assert setup_tracing(Settings(tracing_enabled=False)) is None
    tracing.instrument_engine(engine)
    tracing.flush()

    assert not _db_listeners_attached(engine)
    assert not SQLAlchemyInstrumentor().is_instrumented_by_opentelemetry


def test_store_worker_round_is_one_root_span_with_its_sql_as_children(monkeypatch):
    from app.core.ports.contracts.queue_message import ReportBatch
    from app.entrypoints.store_worker.consumer import SqsReportConsumer
    from tests.conftest import FakeMessageQueue

    handle, exporter = _process_tracing(monkeypatch)
    engine = create_engine("sqlite://")
    try:
        tracing.instrument_engine(engine)

        class Usecase:
            def execute(self, batch):
                _select_one(engine)

        queue = FakeMessageQueue()
        queue.enqueue([ReportBatch(items=[]).to_json()])
        consumer = SqsReportConsumer(queue, Usecase(), receive_max=10, wait_seconds=0, probe=lambda: None)
        consumer.run_once()
        consumer.run_once()  # 빈 바퀴는 트레이스를 남기지 않는다
        tracing.flush()

        spans = exporter.get_finished_spans()
        (root,) = [s for s in spans if s.name == "store_worker.batch"]
        assert root.parent is None
        assert root.attributes["tempio.store.messages"] == 1
        assert root.attributes["tempio.db.query_count"] == 1
        (select,) = [s for s in spans if s.name == "SELECT"]
        assert select.parent.span_id == root.context.span_id
    finally:
        handle.shutdown()


def _runner(prefix, handle_fn):
    from app.entrypoints.sqs_lambda import SqsLambdaRunner

    return SqsLambdaRunner(
        parse=lambda body: SimpleNamespace(kind="bucket"), handle=handle_fn, event_prefix=prefix
    )


def _sqs_event(*message_ids):
    return {
        "Records": [
            {"messageId": m, "body": "{}", "attributes": {}, "eventSourceARN": "arn:aws:sqs:r:0:q"}
            for m in message_ids
        ]
    }


def test_lambda_message_is_a_root_span_named_by_path_and_flushed_before_returning(monkeypatch):
    # 배치 프로세서는 5초마다 내보낸다 — 호출이 돌아온 직후 exporter 에 있으면 핸들러가 flush 한 것이다.
    handle, exporter = _process_tracing(monkeypatch, ratio="1")
    engine = create_engine("sqlite://")
    try:
        tracing.instrument_engine(engine)

        async def handle_job(job):
            _select_one(engine)

        result = _runner("schedule", handle_job)(_sqs_event("m1", "m2"), None)

        assert result == {"batchItemFailures": []}
        spans = exporter.get_finished_spans()
        roots = [s for s in spans if s.name == "lambda.schedule.bucket"]
        assert len(roots) == 2 and all(s.parent is None for s in roots)
        assert all(s.attributes["tempio.db.query_count"] == 1 for s in roots)
        assert sorted(s.attributes["messaging.message.id"] for s in roots) == ["m1", "m2"]
        selects = [s for s in spans if s.name == "SELECT"]
        assert {s.parent.span_id for s in selects} == {s.context.span_id for s in roots}
    finally:
        handle.shutdown()


def test_lambda_flushes_even_when_the_handler_fails_and_keeps_the_failed_span(monkeypatch):
    handle, exporter = _process_tracing(monkeypatch, ratio="1")
    try:

        async def boom(job):
            raise RuntimeError("boom")

        result = _runner("control", boom)(_sqs_event("m1"), None)

        assert result == {"batchItemFailures": [{"itemIdentifier": "m1"}]}
        assert [s.name for s in exporter.get_finished_spans()] == ["lambda.control.bucket"]
    finally:
        handle.shutdown()


ONCE_PER_TICK = ("zone_schedule_tick", "lambda.schedule.trigger")
PER_MESSAGE = (
    "lambda.schedule.bucket",
    "lambda.control.auto",
    "lambda.control.manual",
    "lambda.watchdog.check",
    "store_worker.batch",
    "mqtt.receive",
)


def _kept_names(monkeypatch, ratio):
    handle, exporter = _process_tracing(monkeypatch, ratio=ratio)
    try:
        for name in (*ONCE_PER_TICK, *PER_MESSAGE):
            with span(name):
                pass
        tracing.flush()
        return sorted(s.name for s in exporter.get_finished_spans())
    finally:
        handle.shutdown()


def test_sampler_always_keeps_only_the_once_per_tick_roots(monkeypatch):
    assert _kept_names(monkeypatch, "0") == sorted(ONCE_PER_TICK)


def test_sampler_keeps_per_message_roots_when_ratio_is_one(monkeypatch):
    assert _kept_names(monkeypatch, "1") == sorted((*ONCE_PER_TICK, *PER_MESSAGE))


def test_flush_with_no_sampled_span_does_not_touch_the_exporter(monkeypatch):
    class CountingExporter(InMemorySpanExporter):
        exports = 0

        def export(self, spans):
            type(self).exports += 1
            return super().export(spans)

    monkeypatch.setenv("OTEL_TRACES_SAMPLER_ARG", "0")
    handle = setup_tracing(Settings(tracing_enabled=True), span_exporter=CountingExporter())
    try:
        with span("lambda.control.auto"):
            pass
        tracing.flush()
        assert CountingExporter.exports == 0
    finally:
        handle.shutdown()


def test_disabled_workers_and_lambda_runner_do_not_load_opentelemetry():
    code = (
        "import sys, asyncio\n"
        "from types import SimpleNamespace\n"
        "from app.entrypoints.sqs_lambda import SqsLambdaRunner\n"
        "import app.entrypoints.store_worker.consumer, app.entrypoints.store_worker.build\n"
        "async def h(job): pass\n"
        "r = SqsLambdaRunner(parse=lambda b: SimpleNamespace(kind='k'), handle=h, event_prefix='schedule')\n"
        "r({'Records': [{'messageId': 'm', 'body': '{}'}]}, None)\n"
        "from app.entrypoints.store_worker.build import build\n"
        "from app.common.config import Settings\n"
        "from tests.conftest import FakeMessageQueue\n"
        "build(Settings(database_url='sqlite://'), FakeMessageQueue())\n"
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
