"""`app.entrypoints.store_worker.build` — 저장 워커 조립. DB 에 붙지 않고 객체만 잇는다."""

from app.common.config import Settings
from app.entrypoints.store_worker.build import build
from app.entrypoints.store_worker.consumer import SqsReportConsumer
from tests.conftest import FakeMessageQueue


def test_build_wires_the_consumer_onto_the_given_queue():
    queue = FakeMessageQueue()

    consumer = build(Settings(), queue)

    assert isinstance(consumer, SqsReportConsumer)
    assert consumer.queue is queue
