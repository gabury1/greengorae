"""`SqsMessageQueue` — boto3 호출을 포트 셋으로 감싸는 얇은 어댑터. 여기서는 가짜 클라이언트로 잰다.

SQS 의 약속 자체(visibility · 순서)는 tests/integration 이 ElasticMQ 로 같은 계약 테스트를 돌려 잰다.
"""

import pytest

from app.core.adapters.outbound.queue.sqs_message_queue import (
    SQS_MAX_BATCH,
    SQS_MAX_BODY_BYTES,
    SqsMessageQueue,
    make_sqs_client,
)

QUEUE_URL = "http://elasticmq:9324/000000000000/greengorae-report"


class _FakeSqsClient:
    """boto3 `sqs` 클라이언트의 세 호출만 흉내 낸다. 호출 인자를 그대로 기록한다."""

    def __init__(self, failed_ids_per_call: list[list[str]] | None = None):
        self.calls: list[tuple[str, dict]] = []
        self.failed_ids_per_call = failed_ids_per_call or []
        self.messages_to_return: list[dict] = []

    def send_message_batch(self, **kwargs):
        self.calls.append(("send_message_batch", kwargs))
        call_index = sum(1 for name, _ in self.calls if name == "send_message_batch") - 1
        failed = self.failed_ids_per_call[call_index] if call_index < len(self.failed_ids_per_call) else []
        entries = kwargs["Entries"]
        return {
            "Successful": [{"Id": e["Id"]} for e in entries if e["Id"] not in failed],
            "Failed": [{"Id": i, "Code": "x", "Message": "y", "SenderFault": False} for i in failed],
        }

    def receive_message(self, **kwargs):
        self.calls.append(("receive_message", kwargs))
        return {"Messages": self.messages_to_return} if self.messages_to_return else {}

    def delete_message_batch(self, **kwargs):
        self.calls.append(("delete_message_batch", kwargs))
        return {"Successful": [{"Id": e["Id"]} for e in kwargs["Entries"]], "Failed": []}


def test_enqueue_splits_into_batches_of_ten_against_the_queue_url():
    client = _FakeSqsClient()
    queue = SqsMessageQueue(client=client, queue_url=QUEUE_URL)

    failed = queue.enqueue([f"m{i}" for i in range(23)])

    assert failed == []
    sends = [kw for name, kw in client.calls if name == "send_message_batch"]
    assert [len(kw["Entries"]) for kw in sends] == [10, 10, 3]
    assert all(kw["QueueUrl"] == QUEUE_URL for kw in sends)
    assert [e["MessageBody"] for e in sends[1]["Entries"]] == [f"m{i}" for i in range(10, 20)]
    assert SQS_MAX_BATCH == 10


def test_enqueue_maps_failed_entries_back_to_indexes_in_the_original_list():
    # 둘째 묶음(index 10~19)의 둘째 항목과 셋째 묶음의 첫 항목이 실패
    client = _FakeSqsClient(failed_ids_per_call=[[], ["1"], ["0"]])
    queue = SqsMessageQueue(client=client, queue_url=QUEUE_URL)

    failed = queue.enqueue([f"m{i}" for i in range(23)])

    assert failed == [11, 20]


def test_enqueue_refuses_a_body_over_the_sqs_limit_before_calling():
    client = _FakeSqsClient()
    queue = SqsMessageQueue(client=client, queue_url=QUEUE_URL)

    with pytest.raises(ValueError):
        queue.enqueue(["x" * (SQS_MAX_BODY_BYTES + 1)])

    assert client.calls == []


def test_enqueue_with_nothing_makes_no_call():
    client = _FakeSqsClient()
    queue = SqsMessageQueue(client=client, queue_url=QUEUE_URL)

    assert queue.enqueue([]) == []
    assert client.calls == []


def test_dequeue_asks_for_receive_count_and_maps_the_fields():
    client = _FakeSqsClient()
    client.messages_to_return = [
        {"Body": "a", "ReceiptHandle": "rh-a", "Attributes": {"ApproximateReceiveCount": "1"}},
        {"Body": "b", "ReceiptHandle": "rh-b", "Attributes": {"ApproximateReceiveCount": "3"}},
    ]
    queue = SqsMessageQueue(client=client, queue_url=QUEUE_URL)

    messages = queue.dequeue(max_messages=25, wait_seconds=20)

    assert [(m.body, m.handle, m.received_count) for m in messages] == [("a", "rh-a", 1), ("b", "rh-b", 3)]
    ((_, kw),) = client.calls
    assert kw["QueueUrl"] == QUEUE_URL
    assert kw["MaxNumberOfMessages"] == 10  # SQS 상한. 25 를 달라고 해도 10 까지만
    assert kw["WaitTimeSeconds"] == 20
    assert "ApproximateReceiveCount" in kw["AttributeNames"]


def test_dequeue_on_an_empty_queue_returns_an_empty_list():
    client = _FakeSqsClient()
    queue = SqsMessageQueue(client=client, queue_url=QUEUE_URL)

    assert queue.dequeue(max_messages=10, wait_seconds=0) == []


def test_complete_splits_handles_into_batches_of_ten():
    client = _FakeSqsClient()
    queue = SqsMessageQueue(client=client, queue_url=QUEUE_URL)

    queue.complete([f"rh-{i}" for i in range(12)])

    deletes = [kw for name, kw in client.calls if name == "delete_message_batch"]
    assert [len(kw["Entries"]) for kw in deletes] == [10, 2]
    assert [e["ReceiptHandle"] for e in deletes[1]["Entries"]] == ["rh-10", "rh-11"]


def test_complete_with_nothing_makes_no_call():
    client = _FakeSqsClient()
    queue = SqsMessageQueue(client=client, queue_url=QUEUE_URL)

    queue.complete([])

    assert client.calls == []


def test_the_client_fails_fast_instead_of_holding_a_call_for_minutes():
    # 클라이언트를 만들기만 한다 — 네트워크에 나가지 않는다.
    config = make_sqs_client(endpoint_url="http://localhost:9324", region="elasticmq").meta.config

    assert (config.connect_timeout, config.read_timeout) == (2, 5)
    # botocore 는 `max_attempts`(재시도 수)를 첫 시도를 더한 `total_max_attempts` 로 바꿔 담는다.
    assert config.retries == {"total_max_attempts": 3, "mode": "standard"}


def test_long_poll_consumers_can_raise_the_read_timeout_above_the_wait():
    config = make_sqs_client(
        endpoint_url="http://localhost:9324", region="elasticmq", read_timeout_seconds=25
    ).meta.config

    assert config.read_timeout == 25
    assert config.connect_timeout == 2


def _no_ambient_credentials(monkeypatch, tmp_path) -> None:
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "AWS_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", str(tmp_path / "none"))
    monkeypatch.setenv("AWS_CONFIG_FILE", str(tmp_path / "none"))
    # 인스턴스 메타데이터를 찾으러 나가지 않게 한다(테스트 기계는 EC2 가 아니다).
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "true")


def test_a_local_endpoint_without_credentials_gets_stand_in_credentials(monkeypatch, tmp_path):
    # ElasticMQ 는 자격 증명을 보지 않지만 boto3 는 없으면 서명 단계에서 예외를 낸다.
    _no_ambient_credentials(monkeypatch, tmp_path)

    client = make_sqs_client(endpoint_url="http://localhost:9324", region="elasticmq")

    assert client._request_signer._credentials.access_key == "x"


def test_an_endpoint_with_real_credentials_signs_with_them(monkeypatch, tmp_path):
    # VPC 엔드포인트처럼 주소를 따로 주는 실제 SQS 는 람다 · EC2 역할의 자격 증명으로 서명해야 한다.
    _no_ambient_credentials(monkeypatch, tmp_path)
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIAREALROLEKEY")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "real-secret")

    client = make_sqs_client(
        endpoint_url="https://sqs.ap-northeast-2.amazonaws.com", region="ap-northeast-2"
    )

    assert client._request_signer._credentials.access_key == "AKIAREALROLEKEY"
