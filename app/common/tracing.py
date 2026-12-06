"""common · Tracing — OpenTelemetry 트레이스 계측을 켜고 끈다.

꺼져 있으면(`tracing_enabled` 기본값) opentelemetry 를 import 하지도 않는다 — 꺼진 운영
프로세스가 켜기 전과 같은 모듈만 올리도록 import 를 `setup_tracing` 안으로 늦췄다.
어댑터가 손으로 여는 스팬도 같은 이유로 opentelemetry 를 직접 부르지 않고 `span()` 만 쓴다.

샘플러는 코드가 정한다 — 루트가 틱마다 한 번 도는 둘(`zone_schedule_tick`, 스케줄러 람다의
`lambda.schedule.trigger`)이면 언제나 남기고, 그 밖의 루트(`mqtt.receive`, HTTP 요청,
`store_worker.batch`, `lambda.schedule.bucket`, `lambda.control.*`, `lambda.watchdog.*`)는
`OTEL_TRACES_SAMPLER_ARG` 비율(기본 0.01)로 남긴다. 자식은 부모를 따른다. 버킷 · 제어 메시지는 틱마다
수백 통이고 제어 메시지 하나가 명령 수백 건을 SQL 로 처리해, 다 남기면 스팬이 틱마다 수십만 개라
수집기가 먼저 넘친다. 넘친 수집기에 flush 가 막히면 람다가 늦어져 제어 판정까지 망친다. 이 규칙을
코드가 쥐므로 `OTEL_TRACES_SAMPLER` 는 읽지 않는다.
앱이 아닌 프로세스(저장 워커·람다)는 앱 · 엔진 없이 `setup_tracing(settings)` 로 켜고, 조립기가 엔진을
만들 때마다 `instrument_engine(engine)` 으로 붙인다. 람다는 호출이 끝날 때 `flush()` 로 스팬을 내보낸다 —
호출 사이에 실행 환경이 얼면 배치 프로세서의 남은 스팬이 사라진다.
엔드포인트는 SDK 가 표준 환경변수 `OTEL_EXPORTER_OTLP_ENDPOINT` 에서 읽는다.

틱 스팬에는 그 틱 동안 돈 SQL 의 수와 DB 시간 합계를 속성으로 단다(`tempio.db.query_count`,
`tempio.db.duration_ms`). SQL 스팬도 자식으로 남지만, 트레이스가 잘리거나 스팬이 버려져도
틱 한 줄만 보고 DB 몫을 읽을 수 있게 하는 요약값이다.

Valkey 는 왕복마다 스팬 하나를 남긴다(`valkey <명령>`, 파이프라인은 `valkey pipeline` 하나에 실은 명령 수).
같은 틱 스팬에 왕복 수와 시간 합계도 싣는다(`tempio.cache.call_count`, `tempio.cache.duration_ms`).
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from fastapi import FastAPI
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SpanExporter
    from opentelemetry.sdk.trace.sampling import Sampler
    from opentelemetry.trace import Tracer
    from sqlalchemy.engine import Engine

    from app.common.config import Settings

# 손 스팬을 여는 tracer. 켜져 있는 동안만 채워진다 — 비어 있으면 `span()` 은 아무것도 안 연다.
# 전역 `trace.get_tracer` 를 쓰지 않는 이유: 전역 프로바이더는 프로세스당 한 번만 등록되는데,
# 손 스팬은 지금 켜진 프로바이더로 가야 한다.
_tracer: Tracer | None = None

# 늘 남기는 루트 이름의 앞머리. 그 밖의 루트는 비율로 거른다.
ALWAYS_SAMPLED_ROOTS = ("zone_schedule_tick", "lambda.schedule.trigger")

# 람다 호출이 끝날 때 스팬을 내보내는 데 기다리는 상한(ms).
_FLUSH_TIMEOUT_MS = 2000

# 켜져 있는 동안의 손잡이. `instrument_engine` · `flush` 가 쓴다.
_handle: TracingHandle | None = None
_DEFAULT_SAMPLE_RATIO = 0.01


class _QueryTally:
    """스팬 하나 동안 돈 SQL 의 수와 시간 합계.

    `asyncio.to_thread` 는 contextvars 를 복사하지만 값은 같은 객체를 가리키므로, 워커 스레드의
    SQL 도 이 객체에 더해진다. 워커가 여럿 동시에 더할 수 있어 잠근다.
    """

    def __init__(self) -> None:
        self.count = 0
        self.seconds = 0.0
        self.cache_count = 0
        self.cache_seconds = 0.0
        self._lock = threading.Lock()

    def add(self, seconds: float) -> None:
        with self._lock:
            self.count += 1
            self.seconds += seconds

    def add_cache(self, seconds: float) -> None:
        with self._lock:
            self.cache_count += 1
            self.cache_seconds += seconds


# `count_queries=True` 로 연 스팬 안에서만 채워진다. 비어 있으면 리스너는 아무것도 안 센다.
_query_tally: ContextVar[_QueryTally | None] = ContextVar("tempio_query_tally", default=None)
# Valkey 왕복 안에서 또 왕복이 돌 때(파이프라인이 스크립트 유무를 먼저 묻는다) 참이다.
_inside_cache_call: ContextVar[bool] = ContextVar("tempio_inside_cache_call", default=False)
# 커서 실행 시작 시각을 connection.info 에 두는 열쇠. 한 연결은 한 번에 한 스레드만 쓴다.
_QUERY_STARTED_AT = "tempio_query_started_at"


def _before_cursor_execute(conn, cursor, statement, parameters, context, executemany) -> None:
    if _query_tally.get() is not None:
        conn.info[_QUERY_STARTED_AT] = time.perf_counter()


def _after_cursor_execute(conn, cursor, statement, parameters, context, executemany) -> None:
    tally = _query_tally.get()
    # 실패한 실행은 after 가 불리지 않아 시작 시각이 남는다 — 다음 before 가 덮어쓴다.
    started_at = conn.info.pop(_QUERY_STARTED_AT, None)
    if tally is not None and started_at is not None:
        tally.add(time.perf_counter() - started_at)


class SpanLike(Protocol):
    def set_attribute(self, key: str, value: Any) -> None: ...


class _NoopSpan:
    def set_attribute(self, key: str, value: Any) -> None:
        pass


_NOOP_SPAN = _NoopSpan()


@contextmanager
def span(
    name: str,
    attributes: Mapping[str, Any] | None = None,
    *,
    count_queries: bool = False,
) -> Iterator[SpanLike]:
    """현재 컨텍스트 아래에 스팬 하나를 열고 그것을 현재로 세운다. 꺼져 있으면 빈 대역을 준다.

    현재로 세우므로 안에서 낸 SQL·httpx 스팬과 `asyncio.to_thread` 로 넘긴 콜백의 스팬이
    이 스팬의 자식으로 붙는다(to_thread 는 contextvars 를 복사한다).
    속성 키가 `messaging.system` 처럼 점을 품어서 키워드 인자가 아니라 매핑으로 받는다.

    `count_queries` 면 스팬이 닫힐 때 그 안에서 돈 SQL 의 수와 DB 시간 합계(ms)를 싣는다.
    예외로 빠져나가도 싣는다 — 실패한 틱이 DB 에서 얼마를 썼는지가 오히려 궁금한 값이다.
    """
    if _tracer is None:
        yield _NOOP_SPAN
        return
    with _tracer.start_as_current_span(name, attributes=attributes) as current:
        if not count_queries:
            yield current
            return
        tally = _QueryTally()
        token = _query_tally.set(tally)
        try:
            yield current
        finally:
            _query_tally.reset(token)
            current.set_attribute("tempio.db.query_count", tally.count)
            current.set_attribute("tempio.db.duration_ms", tally.seconds * 1000)
            current.set_attribute("tempio.cache.call_count", tally.cache_count)
            current.set_attribute("tempio.cache.duration_ms", tally.cache_seconds * 1000)


def _run_cache_call(name: str, attributes: Mapping[str, Any] | None, call: Callable[[], Any]) -> Any:
    """Valkey 왕복 하나를 스팬으로 남기고, 열려 있는 집계에 더한다.

    왕복 안에서 도는 왕복은 수만 세고 시간은 더하지 않는다 — 바깥 왕복의 시간에 이미 들어 있다.
    """
    tally = _query_tally.get()
    nested = _inside_cache_call.get()
    token = _inside_cache_call.set(True)
    try:
        with span(name, attributes):
            started_at = time.perf_counter()
            try:
                return call()
            finally:
                if tally is not None:
                    tally.add_cache(0.0 if nested else time.perf_counter() - started_at)
    finally:
        _inside_cache_call.reset(token)


@dataclass
class TracingHandle:
    provider: TracerProvider
    _uninstrumenters: list[Callable[[], None]] = field(default_factory=list)

    def instrument_engine(self, engine: Engine) -> None:
        """엔진의 SQL 을 스팬으로 남기고, `count_queries` 스팬이 세도록 리스너를 붙인다."""
        from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor
        from sqlalchemy import event

        SQLAlchemyInstrumentor().instrument(engine=engine, tracer_provider=self.provider)
        self._uninstrumenters.append(SQLAlchemyInstrumentor().uninstrument)

        # 켜질 때만 붙여 꺼진 프로세스의 SQL 은 이벤트 하나 더 거치지 않는다.
        for name, listener in (
            ("before_cursor_execute", _before_cursor_execute),
            ("after_cursor_execute", _after_cursor_execute),
        ):
            event.listen(engine, name, listener)
            self._uninstrumenters.append(
                lambda name=name, listener=listener: event.remove(engine, name, listener)
            )

    def instrument_cache(self) -> None:
        """Valkey 클라이언트의 왕복을 스팬으로 남긴다.

        클라이언트 객체가 아니라 클래스의 메서드를 갈아 끼운다 — 파이프라인은 저장소가 그때그때
        `client.pipeline()` 으로 만들어 객체를 미리 쥘 수 없다.
        """
        import valkey
        from valkey.client import Pipeline

        execute_command = valkey.Valkey.execute_command
        immediate_execute_command = Pipeline.immediate_execute_command
        execute = Pipeline.execute

        def traced_execute_command(client, *args, **options):
            return _run_cache_call(
                f"valkey {args[0]}", None, lambda: execute_command(client, *args, **options)
            )

        def traced_immediate_execute_command(pipeline, *args, **options):
            return _run_cache_call(
                f"valkey {args[0]}", None, lambda: immediate_execute_command(pipeline, *args, **options)
            )

        def traced_execute(pipeline, raise_on_error: bool = True):
            queued = {"tempio.cache.commands": len(pipeline.command_stack)}
            return _run_cache_call("valkey pipeline", queued, lambda: execute(pipeline, raise_on_error))

        for owner, name, traced, original in (
            (valkey.Valkey, "execute_command", traced_execute_command, execute_command),
            (
                Pipeline,
                "immediate_execute_command",
                traced_immediate_execute_command,
                immediate_execute_command,
            ),
            (Pipeline, "execute", traced_execute, execute),
        ):
            setattr(owner, name, traced)
            self._uninstrumenters.append(
                lambda owner=owner, name=name, original=original: setattr(owner, name, original)
            )

    def shutdown(self) -> None:
        """계측을 걷고, 쌓인 스팬을 내보낸 뒤 프로바이더를 닫는다."""
        global _tracer, _handle
        _tracer = None
        _handle = None
        while self._uninstrumenters:
            self._uninstrumenters.pop()()
        # BatchSpanProcessor 는 shutdown 에서 큐에 남은 스팬을 다 내보내고 멈춘다.
        self.provider.shutdown()


def _sample_ratio_from_env() -> float:
    """`OTEL_TRACES_SAMPLER_ARG` 를 0~1 비율로 읽는다. 비었거나 못 읽거나 범위 밖이면 기본값."""
    raw = os.environ.get("OTEL_TRACES_SAMPLER_ARG", "")
    try:
        ratio = float(raw)
    except ValueError:
        return _DEFAULT_SAMPLE_RATIO
    return ratio if 0.0 <= ratio <= 1.0 else _DEFAULT_SAMPLE_RATIO


def _build_sampler(ratio: float) -> Sampler:
    """틱 루트는 언제나, 나머지 루트는 비율로, 자식은 부모를 따르는 샘플러.

    SDK 의 Sampler 를 물려받아야 해서 클래스를 켜질 때 만든다 — 모듈 머리에 두면 꺼진
    프로세스도 opentelemetry 를 올린다.
    """
    from opentelemetry.sdk.trace.sampling import ALWAYS_ON, ParentBased, Sampler, TraceIdRatioBased

    class _TickAlwaysOtherwiseRatio(Sampler):
        def __init__(self, ratio: float) -> None:
            self._ratio = TraceIdRatioBased(ratio)

        def should_sample(
            self, parent_context, trace_id, name, kind=None, attributes=None, links=None, trace_state=None
        ):
            chosen = ALWAYS_ON if name in ALWAYS_SAMPLED_ROOTS else self._ratio
            return chosen.should_sample(parent_context, trace_id, name, kind, attributes, links, trace_state)

        def get_description(self) -> str:
            return f"TickAlwaysOtherwise{{{self._ratio.get_description()}}}"

    return ParentBased(root=_TickAlwaysOtherwiseRatio(ratio))


def instrument_engine(engine: Engine) -> None:
    """켜져 있으면 엔진의 SQL 을 스팬으로 남긴다. 꺼져 있으면 아무것도 안 한다.

    조립기가 엔진을 만든 자리에서 부른다 — 프로세스 전체 계측(`create_engine` 가로채기)은 조립기가
    `from sqlalchemy import create_engine` 으로 이미 원본을 쥐고 있어 닿지 않는다.
    """
    if _handle is not None:
        _handle.instrument_engine(engine)


def flush() -> None:
    """쌓인 스팬을 지금 내보낸다. 꺼져 있으면 아무것도 안 한다. 얼기 직전의 람다가 부른다."""
    if _handle is not None:
        _handle.provider.force_flush(_FLUSH_TIMEOUT_MS)


def setup_tracing(
    settings: Settings,
    app: FastAPI | None = None,
    engine: Engine | None = None,
    *,
    span_exporter: SpanExporter | None = None,
) -> TracingHandle | None:
    """계측을 붙이고 종료 때 걷을 손잡이를 돌려준다. 꺼져 있으면 아무것도 안 하고 None.

    `app` 을 주면 FastAPI 요청을, `engine` 을 주면 그 엔진의 SQL 을 계측한다. 둘 다 비우면 프로바이더 ·
    손 스팬 · httpx 만 켠다(저장 워커 · 람다 — 엔진은 조립기가 `instrument_engine` 으로 붙인다).
    `span_exporter` 를 비우면 OTLP/HTTP 로 내보낸다. 테스트가 메모리 exporter 를 꽂는 자리다.
    """
    global _tracer, _handle
    if not settings.tracing_enabled:
        return None

    from opentelemetry import trace
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
    from opentelemetry.sdk.resources import SERVICE_NAME, Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    # Loki 스트림 라벨과 같은 이름을 써야 Grafana 에서 로그와 트레이스가 한 서비스로 묶인다.
    provider = TracerProvider(
        resource=Resource.create({SERVICE_NAME: settings.service_name}),
        sampler=_build_sampler(_sample_ratio_from_env()),
    )
    provider.add_span_processor(BatchSpanProcessor(span_exporter or OTLPSpanExporter()))
    # 전역 등록은 프로세스당 한 번만 먹는다. 계측기와 손 스팬에는 provider 를 직접 넘기므로
    # 두 번째 호출(테스트)이 무시돼도 스팬은 이 provider 로 간다.
    trace.set_tracer_provider(provider)
    _tracer = provider.get_tracer(__name__)

    handle = TracingHandle(provider=provider)
    _handle = handle

    if app is not None:
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

        FastAPIInstrumentor.instrument_app(app, tracer_provider=provider)
        handle._uninstrumenters.append(lambda: FastAPIInstrumentor.uninstrument_app(app))
        # 계측은 `build_middleware_stack` 을 갈아 끼울 뿐이라, 이미 스택이 만들어진 뒤
        # (lifespan 안에서 부르면 언제나 그렇다)에는 다시 지어야 요청에 붙는다.
        # `uninstrument_app` 도 같은 방식으로 스택을 다시 짓는다.
        if app.middleware_stack is not None:
            app.middleware_stack = app.build_middleware_stack()

    if engine is not None:
        handle.instrument_engine(engine)

    HTTPXClientInstrumentor().instrument(tracer_provider=provider)
    handle._uninstrumenters.append(HTTPXClientInstrumentor().uninstrument)
    handle.instrument_cache()

    return handle
