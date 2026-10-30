"""`app.entrypoints.store_worker.build` — 저장 워커 조립. DB 에 붙지 않고 객체만 잇는다."""

from app.common.config import Settings
from app.entrypoints.store_worker.build import build
from app.entrypoints.store_worker.consumer import SqsReportConsumer
from tests.conftest import FakeMessageQueue


def test_build_connects_the_consumer_to_the_given_queue():
    queue = FakeMessageQueue()

    consumer = build(Settings(), queue)

    assert isinstance(consumer, SqsReportConsumer)
    assert consumer.queue is queue


def test_the_database_probe_reports_down_when_nothing_listens():
    # 아무도 안 듣는 포트 — 확인이 예외로 새지 않고 「아직 아니다」가 된다
    settings = Settings(
        database_url="postgresql+psycopg://tempio:tempio@127.0.0.1:9/tempio?connect_timeout=1"
    )

    assert build(settings, FakeMessageQueue()).database_ready() is False


def test_a_round_with_the_database_down_keeps_the_message():
    """진짜 드라이버의 접속 실패가 「멈춤」으로 갈린다 — 통은 그대로 남는다."""
    import json
    from datetime import UTC, datetime

    import pytest

    from app.core.ports.contracts.queue_message import ReportBatch, ReportItem
    from app.entrypoints.store_worker.consumer import DatabaseUnavailable

    queue = FakeMessageQueue()
    raw = {"node_id": "9e:1f:00:00:0a:02", "node_type": "sensor", "temperature": 24.0}
    item = ReportItem(hub_mac="9E:1F:00:00:0A:01", received_at=datetime.now(UTC), raw=json.dumps(raw))
    queue.enqueue([ReportBatch(items=[item]).to_json()])
    settings = Settings(
        database_url="postgresql+psycopg://tempio:tempio@127.0.0.1:9/tempio?connect_timeout=1"
    )

    with pytest.raises(DatabaseUnavailable):
        build(settings, queue).run_once()

    assert len(queue.entries) == 1
