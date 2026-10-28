"""SQS 로 `MessageQueue` 포트를 구현하는 어댑터. boto3 호출 셋을 포트 모양으로 감싼다."""

import boto3

from app.core.ports.contracts.queue_message import QueueMessage
from app.core.ports.external.message_queue import MessageQueue

# SQS 가 정한 상한 둘. 묶음 호출(send · delete)은 한 번에 10건까지, 본문은 256KiB 까지다.
# 어댑터가 쪼개고(묶음) 거부하는(본문) 기준이라 호출자는 이 값을 몰라도 된다.
SQS_MAX_BATCH = 10
SQS_MAX_BODY_BYTES = 262_144


def make_sqs_client(*, endpoint_url: str, region: str):
    """boto3 `sqs` 클라이언트를 만든다. `endpoint_url` 이 비면 실제 SQS 다.

    ElasticMQ 는 자격 증명을 검사하지 않지만 boto3 는 없으면 서명 단계에서 예외를 내므로,
    `endpoint_url` 이 있을 때만 더미를 넣는다. 실제 SQS 는 기본 체인(환경 변수 · EC2 역할)을 탄다.
    """
    credentials = {"aws_access_key_id": "x", "aws_secret_access_key": "x"} if endpoint_url else {}
    return boto3.client("sqs", region_name=region, endpoint_url=endpoint_url or None, **credentials)


class SqsMessageQueue(MessageQueue):
    """큐 URL 하나에 묶인 SQS 어댑터. boto3 가 던지는 예외는 번역하지 않고 그대로 올린다."""

    def __init__(self, *, client, queue_url: str):
        self.client = client
        self.queue_url = queue_url

    def enqueue(self, bodies: list[str]) -> list[int]:
        # 본문 상한은 호출 전에 전부 잰다 — 셋째 묶음에서 거부되면 앞 묶음은 이미 들어가 있어
        # 호출자가 어디까지 넣었는지 알 수 없다.
        for index, body in enumerate(bodies):
            size = len(body.encode("utf-8"))
            if size > SQS_MAX_BODY_BYTES:
                raise ValueError(f"SQS 본문 상한({SQS_MAX_BODY_BYTES}B)을 넘는다: bodies[{index}] {size}B")
        failed_indexes: list[int] = []
        for start in range(0, len(bodies), SQS_MAX_BATCH):
            chunk = bodies[start : start + SQS_MAX_BATCH]
            # Id 는 묶음 안 위치다. 응답의 Failed 가 Id 로 돌아오므로 `start` 를 더해 원래 index 로 되돌린다.
            entries = [{"Id": str(i), "MessageBody": body} for i, body in enumerate(chunk)]
            response = self.client.send_message_batch(QueueUrl=self.queue_url, Entries=entries)
            failed_indexes.extend(start + int(failed["Id"]) for failed in response.get("Failed", []))
        return failed_indexes

    def dequeue(self, max_messages: int, wait_seconds: int) -> list[QueueMessage]:
        response = self.client.receive_message(
            QueueUrl=self.queue_url,
            MaxNumberOfMessages=min(max_messages, SQS_MAX_BATCH),
            WaitTimeSeconds=wait_seconds,
            AttributeNames=["ApproximateReceiveCount"],
        )
        # 비어 있으면 SQS 는 `Messages` 키 자체를 빼고 돌려준다.
        return [
            QueueMessage(
                body=message["Body"],
                handle=message["ReceiptHandle"],
                received_count=int(message["Attributes"]["ApproximateReceiveCount"]),
            )
            for message in response.get("Messages", [])
        ]

    def complete(self, handles: list[str]) -> None:
        # 이미 지워졌거나 만료된 handle 은 응답의 Failed 로 돌아온다 — 포트 약속대로 조용히 건너뛴다.
        for start in range(0, len(handles), SQS_MAX_BATCH):
            chunk = handles[start : start + SQS_MAX_BATCH]
            entries = [{"Id": str(i), "ReceiptHandle": handle} for i, handle in enumerate(chunk)]
            self.client.delete_message_batch(QueueUrl=self.queue_url, Entries=entries)
