"""Valkey 왕복이 스팬으로 남고, `count_queries` 스팬이 그 수와 시간을 싣는지 진짜 Valkey 로 잰다.

접속은 `TEMPIO_TEST_CACHE_URL`. 없으면 skip, `TEMPIO_REQUIRE_CACHE=1` 이면 대신 실패한다.
"""

import os

import pytest
import valkey
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from valkey.client import Pipeline

from app.common.config import Settings
from app.common.tracing import setup_tracing, span

URL_ENV = "TEMPIO_TEST_CACHE_URL"
REQUIRE_ENV = "TEMPIO_REQUIRE_CACHE"
KEY = "test:tracing-cache"
SCRIPT = "return server.call('INCR', KEYS[1])"


def _url() -> str:
    url = os.environ.get(URL_ENV, "")
    if url:
        return url
    reason = f"{URL_ENV} 가 없어 Valkey 계측 테스트를 건너뛴다"
    if os.environ.get(REQUIRE_ENV) == "1":
        raise RuntimeError(f"{REQUIRE_ENV}=1 — {reason}")
    pytest.skip(reason)


@pytest.fixture()
def client():
    client = valkey.Valkey.from_url(_url())
    client.delete(KEY)
    yield client
    client.delete(KEY)
    client.close()


@pytest.fixture()
def traced(monkeypatch):
    monkeypatch.setenv("OTEL_TRACES_SAMPLER_ARG", "1")
    exporter = InMemorySpanExporter()
    handle = setup_tracing(Settings(tracing_enabled=True), span_exporter=exporter)
    yield handle, exporter
    if handle is not None:
        handle.shutdown()


def _finished(traced) -> dict:
    handle, exporter = traced
    handle.provider.force_flush()
    return {finished.name: finished for finished in exporter.get_finished_spans()}


def test_single_command_leaves_a_span_named_by_the_command(client, traced):
    with span("root", count_queries=True):
        client.set(KEY, 1)

    spans = _finished(traced)

    assert spans["valkey SET"].parent.span_id == spans["root"].context.span_id
    assert spans["root"].attributes["tempio.cache.call_count"] == 1
    assert spans["root"].attributes["tempio.cache.duration_ms"] > 0


def test_pipeline_is_one_span_carrying_the_number_of_queued_commands(client, traced):
    with span("root", count_queries=True):
        pipeline = client.pipeline(transaction=False)
        pipeline.set(KEY, 1)
        pipeline.incr(KEY)
        pipeline.get(KEY)
        pipeline.execute()

    spans = _finished(traced)

    assert spans["valkey pipeline"].attributes["tempio.cache.commands"] == 3
    assert spans["root"].attributes["tempio.cache.call_count"] == 1


def test_pipeline_with_a_script_counts_the_script_check_as_its_own_round_trip(client, traced):
    script = client.register_script(SCRIPT)

    with span("root", count_queries=True):
        pipeline = client.pipeline(transaction=False)
        script(keys=[KEY], client=pipeline)
        pipeline.execute()

    spans = _finished(traced)
    outer = spans["valkey pipeline"]
    outer_ms = (outer.end_time - outer.start_time) / 1e6

    assert spans["valkey SCRIPT EXISTS"].parent.span_id == outer.context.span_id
    assert spans["root"].attributes["tempio.cache.call_count"] == 2
    # 안쪽 왕복의 시간은 바깥 파이프라인 시간에 이미 들어 있어 한 번만 더한다.
    assert spans["root"].attributes["tempio.cache.duration_ms"] <= outer_ms


def test_span_without_cache_calls_reports_zero(traced):
    with span("root", count_queries=True):
        pass

    assert _finished(traced)["root"].attributes["tempio.cache.call_count"] == 0


def test_shutdown_restores_the_client_methods(monkeypatch):
    execute_command, execute = valkey.Valkey.execute_command, Pipeline.execute
    handle = setup_tracing(Settings(tracing_enabled=True), span_exporter=InMemorySpanExporter())
    assert valkey.Valkey.execute_command is not execute_command

    handle.shutdown()

    assert valkey.Valkey.execute_command is execute_command
    assert Pipeline.execute is execute
