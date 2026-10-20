"""common · Tracing — OpenTelemetry 트레이스 계측을 켜고 끈다.

꺼져 있으면(`tracing_enabled` 기본값) opentelemetry 를 import 하지도 않는다 — 꺼진 운영
프로세스가 켜기 전과 같은 모듈만 올리도록 import 를 `setup_tracing` 안으로 늦췄다.
어댑터가 손으로 여는 스팬도 같은 이유로 opentelemetry 를 직접 부르지 않고 `span()` 만 쓴다.

샘플러는 코드가 정한다 — 루트가 `zone_schedule_tick` 이면 언제나 남기고, 그 밖의 루트
(`mqtt.receive`, HTTP 요청)는 `OTEL_TRACES_SAMPLER_ARG` 비율(기본 0.01)로 남긴다. 자식은
부모를 따른다. 틱은 경계마다 한 번(기본 5분)이라 다 남겨도 적고, 수신·요청은 허브·노드 수에
비례해 늘어 다 남기면 수집기가 먼저 넘친다. 이 규칙을 코드가 쥐므로 `OTEL_TRACES_SAMPLER` 는
읽지 않는다.
엔드포인트는 SDK 가 표준 환경변수 `OTEL_EXPORTER_OTLP_ENDPOINT` 에서 읽는다.

틱 스팬에는 그 틱 동안 돈 SQL 의 수와 DB 시간 합계를 속성으로 단다(`tempio.db.query_count`,
`tempio.db.duration_ms`). SQL 스팬도 자식으로 남지만, 트레이스가 잘리거나 스팬이 버려져도
틱 한 줄만 보고 DB 몫을 읽을 수 있게 하는 요약값이다.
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

# 틱 스팬이 늘 남기는 루트 이름. 그 밖의 루트는 비율로 거른다.
ALWAYS_SAMPLED_ROOT = "zone_schedule_tick"
_DEFAULT_SAMPLE_RATIO = 0.01


class _QueryTally:
    """스팬 하나 동안 돈 SQL 의 수와 시간 합계.

    `asyncio.to_thread` 는 contextvars 를 복사하지만 값은 같은 객체를 가리키므로, 워커 스레드의
    SQL 도 이 객체에 더해진다. 워커가 여럿 동시에 더할 수 있어 잠근다.
    """

    def __init__(self) -> None:
        self.count = 0
        self.seconds = 0.0
        self._lock = threading.Lock()

    def add(self, seconds: float) -> None:
        with self._lock:
            self.count += 1
            self.seconds += seconds


# `count_queries=True` 로 연 스팬 안에서만 채워진다. 비어 있으면 리스너는 아무것도 안 센다.
_query_tally: ContextVar[_QueryTally | None] = ContextVar("tempio_query_tally", default=None)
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


@dataclass
class TracingHandle:
    provider: TracerProvider
    _uninstrumenters: list[Callable[[], None]] = field(default_factory=list)

    def shutdown(self) -> None:
        """계측을 걷고, 쌓인 스팬을 내보낸 뒤 프로바이더를 닫는다."""
        global _tracer
        _tracer = None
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
            chosen = ALWAYS_ON if name == ALWAYS_SAMPLED_ROOT else self._ratio
            return chosen.should_sample(parent_context, trace_id, name, kind, attributes, links, trace_state)

        def get_description(self) -> str:
            return f"TickAlwaysOtherwise{{{self._ratio.get_description()}}}"

    return ParentBased(root=_TickAlwaysOtherwiseRatio(ratio))


def setup_tracing(
    settings: Settings,
    app: FastAPI,
    engine: Engine,
    *,
    span_exporter: SpanExporter | None = None,
) -> TracingHandle | None:
    """계측을 붙이고 종료 때 걷을 손잡이를 돌려준다. 꺼져 있으면 아무것도 안 하고 None.

    `span_exporter` 를 비우면 OTLP/HTTP 로 내보낸다. 테스트가 메모리 exporter 를 꽂는 자리다.
    """
    global _tracer
    if not settings.tracing_enabled:
        return None

    from opentelemetry import trace
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
    from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
    from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor
    from opentelemetry.sdk.resources import SERVICE_NAME, Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor
    from sqlalchemy import event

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

    FastAPIInstrumentor.instrument_app(app, tracer_provider=provider)
    handle._uninstrumenters.append(lambda: FastAPIInstrumentor.uninstrument_app(app))
    # 계측은 `build_middleware_stack` 을 갈아 끼울 뿐이라, 이미 스택이 만들어진 뒤
    # (lifespan 안에서 부르면 언제나 그렇다)에는 다시 지어야 요청에 붙는다.
    # `uninstrument_app` 도 같은 방식으로 스택을 다시 짓는다.
    if app.middleware_stack is not None:
        app.middleware_stack = app.build_middleware_stack()

    SQLAlchemyInstrumentor().instrument(engine=engine, tracer_provider=provider)
    handle._uninstrumenters.append(SQLAlchemyInstrumentor().uninstrument)

    # `count_queries` 스팬의 요약값을 세는 리스너. 켜질 때만 붙여 꺼진 프로세스의 SQL 은
    # 이벤트 하나 더 거치지 않는다.
    for name, listener in (
        ("before_cursor_execute", _before_cursor_execute),
        ("after_cursor_execute", _after_cursor_execute),
    ):
        event.listen(engine, name, listener)
        handle._uninstrumenters.append(
            lambda name=name, listener=listener: event.remove(engine, name, listener)
        )

    HTTPXClientInstrumentor().instrument(tracer_provider=provider)
    handle._uninstrumenters.append(HTTPXClientInstrumentor().uninstrument)

    return handle
