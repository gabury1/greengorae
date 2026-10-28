"""`SqsMessageQueue` 가 진짜 SQS API(ElasticMQ)를 상대로 포트의 계약을 지키는지 잰다.

계약 본문은 tests/unit/test_message_queue_contract.py 의 `MessageQueueContract` 그대로다.
접속 주소는 `TEMPIO_TEST_SQS_ENDPOINT_URL`(로컬 compose 는 http://localhost:9324). 없으면 skip,
`TEMPIO_REQUIRE_SQS=1` 이면 대신 실패한다(CI 에서 전건 skip 이 초록으로 보이는 것을 막는다).
"""

import os
import time
from uuid import uuid4

import pytest

from app.core.adapters.outbound.queue.sqs_message_queue import SqsMessageQueue, make_sqs_client
from tests.unit.test_message_queue_contract import MessageQueueContract

ENDPOINT_ENV = "TEMPIO_TEST_SQS_ENDPOINT_URL"
REQUIRE_ENV = "TEMPIO_REQUIRE_SQS"
VISIBILITY_SECONDS = 1


def _endpoint_url() -> str:
    url = os.environ.get(ENDPOINT_ENV, "")
    if url:
        return url
    reason = f"{ENDPOINT_ENV} 가 없어 ElasticMQ 계약 테스트를 건너뛴다"
    if os.environ.get(REQUIRE_ENV) == "1":
        raise RuntimeError(f"{REQUIRE_ENV}=1 — {reason}")
    pytest.skip(reason)


class TestSqsMessageQueueAgainstElasticMQ(MessageQueueContract):
    @pytest.fixture
    def queue(self):
        client = make_sqs_client(endpoint_url=_endpoint_url(), region="elasticmq")
        name = f"contract-{uuid4().hex[:12]}"
        queue_url = client.create_queue(
            QueueName=name, Attributes={"VisibilityTimeout": str(VISIBILITY_SECONDS)}
        )["QueueUrl"]
        try:
            yield SqsMessageQueue(client=client, queue_url=queue_url)
        finally:
            client.delete_queue(QueueUrl=queue_url)

    @pytest.fixture
    def advance(self):
        def _advance():
            time.sleep(VISIBILITY_SECONDS + 0.3)

        return _advance
