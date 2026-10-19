"""common · Tracing — OpenTelemetry 트레이스 계측을 켜고 끈다.

꺼져 있으면(`tracing_enabled` 기본값) opentelemetry 를 import 하지도 않는다 — 꺼진 운영
프로세스가 켜기 전과 같은 모듈만 올리도록 import 를 `setup_tracing` 안으로 늦췄다.
어댑터가 손으로 여는 스팬도 같은 이유로 opentelemetry 를 직접 부르지 않고 `span()` 만 쓴다.

엔드포인트·샘플러는 설정 칸이 아니라 SDK 가 표준 환경변수에서 읽는다 —
`OTEL_EXPORTER_OTLP_ENDPOINT`, `OTEL_TRACES_SAMPLER`, `OTEL_TRACES_SAMPLER_ARG`.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from fastapi import FastAPI
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SpanExporter
    from opentelemetry.trace import Tracer
    from sqlalchemy.engine import Engine

    from app.common.config import Settings

# 손 스팬을 여는 tracer. 켜져 있는 동안만 채워진다 — 비어 있으면 `span()` 은 아무것도 안 연다.
# 전역 `trace.get_tracer` 를 쓰지 않는 이유: 전역 프로바이더는 프로세스당 한 번만 등록되는데,
# 손 스팬은 지금 켜진 프로바이더로 가야 한다.
_tracer: Tracer | None = None


class SpanLike(Protocol):
    def set_attribute(self, key: str, value: Any) -> None: ...


class _NoopSpan:
    def set_attribute(self, key: str, value: Any) -> None:
        pass


_NOOP_SPAN = _NoopSpan()


@contextmanager
def span(name: str, attributes: Mapping[str, Any] | None = None) -> Iterator[SpanLike]:
    """현재 컨텍스트 아래에 스팬 하나를 열고 그것을 현재로 세운다. 꺼져 있으면 빈 대역을 준다.

    현재로 세우므로 안에서 낸 SQL·httpx 스팬과 `asyncio.to_thread` 로 넘긴 콜백의 스팬이
    이 스팬의 자식으로 붙는다(to_thread 는 contextvars 를 복사한다).
    속성 키가 `messaging.system` 처럼 점을 품어서 키워드 인자가 아니라 매핑으로 받는다.
    """
    if _tracer is None:
        yield _NOOP_SPAN
        return
    with _tracer.start_as_current_span(name, attributes=attributes) as current:
        yield current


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

    # Loki 스트림 라벨과 같은 이름을 써야 Grafana 에서 로그와 트레이스가 한 서비스로 묶인다.
    # sampler 를 넘기지 않으면 SDK 가 OTEL_TRACES_SAMPLER(_ARG) 를 읽는다.
    provider = TracerProvider(resource=Resource.create({SERVICE_NAME: settings.service_name}))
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

    HTTPXClientInstrumentor().instrument(tracer_provider=provider)
    handle._uninstrumenters.append(HTTPXClientInstrumentor().uninstrument)

    return handle
