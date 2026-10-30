"""`app.entrypoints.receiver.build` — 설정 값이 큐 어댑터 · 묶음 전송기 · 구독기에 그대로 들어가는지.

boto3 대신 가짜 SQS 클라이언트를 끼운다. 구독기는 진짜지만 `start` 하지 않으므로 브로커에 붙지 않는다.
"""

import pytest

import app.entrypoints.receiver.build as receiver_build
from app.common.config import Settings
from app.core.adapters.outbound.queue.sqs_message_queue import SqsMessageQueue
from app.core.ports.contracts.queue_message import ReportItem
from app.entrypoints.receiver.forwarder import ReportBatchForwarder
from app.entrypoints.receiver.subscriber import PahoReportSubscriber


class _FakeSqsClient:
    """`make_sqs_client` 가 받은 인자와 `send_message_batch` 호출을 기록한다."""

    def __init__(self, **kwargs):
        self.made_with = kwargs
        self.sent: list[dict] = []

    def send_message_batch(self, **kwargs):
        self.sent.append(kwargs)
        return {"Successful": [{"Id": entry["Id"]} for entry in kwargs["Entries"]]}


def _settings(**overrides) -> Settings:
    values = {
        "mqtt_broker_host": "broker.test",
        "mqtt_broker_port": 1884,
        "sqs_endpoint_url": "http://elasticmq.test:9324",
        "report_queue_url": "http://elasticmq.test:9324/000000000000/reports",
        "aws_region": "eu-test-1",
        "receiver_client_id": "greengorae-rx-7",
        "receiver_share_group": "rx-group",
        "receiver_batch_max": 17,
        "receiver_batch_max_bytes": 12_345,
        "receiver_batch_ms": 250,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


@pytest.fixture
def made(monkeypatch) -> list[_FakeSqsClient]:
    clients: list[_FakeSqsClient] = []

    def fake_make_sqs_client(**kwargs):
        client = _FakeSqsClient(**kwargs)
        clients.append(client)
        return client

    monkeypatch.setattr(receiver_build, "make_sqs_client", fake_make_sqs_client)
    return clients


def test_build_wires_settings_into_queue_forwarder_and_subscriber(made):
    subscriber, forwarder = receiver_build.build(_settings())

    assert len(made) == 1
    assert made[0].made_with == {"endpoint_url": "http://elasticmq.test:9324", "region": "eu-test-1"}

    assert isinstance(forwarder, ReportBatchForwarder)
    assert isinstance(forwarder.queue, SqsMessageQueue)
    assert forwarder.queue.client is made[0]
    assert forwarder.queue.queue_url == "http://elasticmq.test:9324/000000000000/reports"
    assert (forwarder.max_items, forwarder.max_bytes, forwarder.max_wait_seconds) == (17, 12_345, 0.25)

    assert isinstance(subscriber, PahoReportSubscriber)
    assert (subscriber.host, subscriber.port) == ("broker.test", 1884)
    assert subscriber.client_id == "greengorae-rx-7"
    assert subscriber.topic == "$share/rx-group/tempio/+/report"
    assert subscriber.on_report == forwarder.add

    # 구독기가 넘긴 보고가 전송기를 거쳐 그 큐 URL 로 들어간다.
    item = ReportItem.model_validate(
        {"hub_mac": "AA:BB:CC:DD:EE:10", "received_at": "2026-10-30T00:00:00Z", "raw": '{"seq":1}'}
    )
    subscriber.on_report(item, 42)
    assert forwarder.flush() == [42]
    assert [sent["QueueUrl"] for sent in made[0].sent] == ["http://elasticmq.test:9324/000000000000/reports"]


def test_build_refuses_an_empty_report_queue_url(made):
    with pytest.raises(ValueError, match="TEMPIO_REPORT_QUEUE_URL"):
        receiver_build.build(_settings(report_queue_url=""))
    assert made == []
