"""람다 셋(스케줄러 · 제어 워커 · 와치독)이 같이 쓰는 틀 — SQS 이벤트 묶음 하나를 라우터에 넘긴다.

consumer 루프가 하는 일(꺼내기 · 본문 읽기 · 핸들러 · 끝낸 것만 지우기)에서 꺼내기와 지우기를 람다와 SQS
이벤트 소스 매핑이 대신한다. 여기서는 본문을 읽어 라우터의 `handle(job)` 에 넘기고, 못 읽었거나 핸들러가
실패한 메시지만 `batchItemFailures` 로 돌려준다. 매핑에 `ReportBatchItemFailures` 가 켜져 있어야 그
메시지만 큐에 남는다(꺼져 있으면 응답을 보지 않고 묶음 전체를 지운다).

메시지마다 시작 줄 `<앞머리>_message_received` 와 끝 줄 `<앞머리>_message_done` 을 하나씩 남긴다. 시작
줄에는 큐가 받은 시각(`SentTimestamp` — 트리거 큐에서는 EventBridge 가 보낸 시각), 처음 꺼내진 시각
(`ApproximateFirstReceiveTimestamp`), 람다가 손에 쥔 시각을, 끝 줄에는 마친 시각 · 걸린 시간 · 성공 여부를
실어 틱 정각부터 명령이 나가기까지 어디서 늦었는지 가른다. 작업을 읽었으면 두 줄 모두 종류와 `tick_at` ·
`k` · `part`(있는 것만)를 붙여 틱 하나로 모을 수 있게 하고, 못 읽었어도 두 줄은 남긴다.

넘겨받은 묶음을 끝내면 큐에 메시지가 남아 있는 동안 함수가 직접 `receive_message` 로 받아 이어 처리한다
(`TEMPIO_LAMBDA_SELF_RECEIVE_ENABLED`, 기본 켬). 매핑이 다음 묶음을 넘겨줄 때까지 비는 칸을 없애려는 것이다.
이어 받은 것 중 성공한 메시지만 `delete_message_batch` 로 지우고, 실패한 것은 남겨 가시성 시간 뒤 다시 나오게
한다(재시도 한도를 넘으면 실패 큐로 간다). 넘겨받은 묶음의 삭제 · 재시도는 그대로 매핑이 한다.

SQS 묶음이 아닌 이벤트(`Records` 가 없는 것 — EventBridge 핑 `{"version": 1, "kind": "ping"}` 등)는
DB · 큐에 닿지 않고 돌아간다. 실행 환경을 데워 두는 것이 목적이다. 핑에 `hold_ms` 가 있으면 그만큼(최대
5초) 바쁜 채로 있다가 돌아간다 — 실행 환경 하나는 한 번에 호출 하나만 받으므로, 같은 시각에 온 핑 N 개가
서로 겹쳐야 람다가 실행 환경을 N 개 띄운다. 바로 돌아가면 환경 하나가 N 개를 차례로 받는다.
"""

import asyncio
import logging
import time
from datetime import UTC, datetime
from typing import Any, Awaitable, Callable, Generic, TypeVar

from app.common import tracing
from app.common.config import Settings
from app.core.adapters.outbound.queue.sqs_message_queue import make_sqs_client

logger = logging.getLogger(__name__)

JobT = TypeVar("JobT")

# 작업에 있으면 시각 줄에 붙이는 칸. 틱 하나(`tick_at`)와 그 몫(`k` · `part`)으로 줄을 모은다.
_JOB_KEYS = ("tick_at", "k", "part")

# 핑을 붙잡는 상한(초). 잘못 넣은 값이 람다 시간 상한을 다 쓰지 않게 막는다.
_PING_HOLD_MAX_S = 5.0

# SQS `receive_message` 한 번의 상한.
_SQS_RECEIVE_MAX = 10


class SqsLambdaRunner(Generic[JobT]):
    """람다 핸들러 한 벌. 이벤트 루프 하나를 쥐고, 같은 실행 환경의 호출마다 그 루프에서 묶음을 돈다.

    루프를 호출마다 새로 만들지 않는 까닭: 제어 워커의 MQTT 발행기처럼 연결을 연 루프에 묶이는 자원이
    있다. 같은 루프를 다시 쓰면 앞 호출에서 연 연결을 다음 호출이 그대로 쓴다(끊겼으면 발행기가 다시 붙는다).
    """

    def __init__(
        self,
        *,
        parse: Callable[[str], JobT],
        handle: Callable[[JobT], Awaitable[None]],
        event_prefix: str,
        self_receive: bool | None = None,
        self_receive_margin_ms: int | None = None,
        self_receive_batch: int | None = None,
        sqs_client: Any = None,
    ):
        """
        Args:
            parse: 본문 → 작업. 못 읽으면 `ValueError`(pydantic `ValidationError` 포함).
            handle: 라우터의 `handle`. consumer 루프가 쓰는 것과 같은 것이다.
            event_prefix: 관측 이벤트 이름 앞머리. consumer 와 같은 이름(`<앞머리>_job_invalid` ·
                `<앞머리>_job_failed`)으로 남긴다.
            self_receive: 묶음을 끝낸 뒤 직접 이어 받을지. None 이면 설정(`TEMPIO_LAMBDA_SELF_RECEIVE_ENABLED`).
            self_receive_margin_ms: 남은 시간이 이보다 적으면 더 받지 않는다. None 이면 설정.
            self_receive_batch: 이어 받을 때 한 번에 받는 수(1 ~ 10 으로 접는다). None 이면 설정(`TEMPIO_LAMBDA_SELF_RECEIVE_BATCH`).
                매핑이 넘겨준 수가 아니라 이 값을 쓴다 — 틱 첫머리에는 매핑이 하나씩 넘겨준다.
            sqs_client: 이어 받기에 쓸 boto3 클라이언트. None 이면 처음 필요할 때 한 번 만든다(테스트용 주입 자리).
        """
        self.parse = parse
        self.handle = handle
        self.event_prefix = event_prefix
        self.loop = asyncio.new_event_loop()
        if self_receive is None or self_receive_margin_ms is None or self_receive_batch is None:
            settings = Settings()
            self_receive = settings.lambda_self_receive_enabled if self_receive is None else self_receive
            if self_receive_margin_ms is None:
                self_receive_margin_ms = settings.lambda_self_receive_margin_ms
            if self_receive_batch is None:
                self_receive_batch = settings.lambda_self_receive_batch
        self.self_receive = self_receive
        self.self_receive_margin_ms = self_receive_margin_ms
        self.self_receive_batch = max(1, min(self_receive_batch, _SQS_RECEIVE_MAX))
        self.sqs_client = sqs_client

    def __call__(self, event: Any, context: Any) -> dict:
        """람다 핸들러. SQS 묶음이면 처리해 실패한 메시지 id 를, 아니면 빈 목록을 돌려준다."""
        if not (isinstance(event, dict) and "Records" in event):
            if isinstance(event, dict) and event.get("kind") == "ping":
                self.hold_ping(event.get("hold_ms"))
            return {"batchItemFailures": []}
        try:
            return self.loop.run_until_complete(self.handle_and_drain(event["Records"], context))
        finally:
            # 호출이 끝나면 실행 환경이 언다 — 배치 프로세서가 쥔 스팬은 지금 내보내야 한다.
            tracing.flush()

    def hold_ping(self, hold_ms: Any) -> None:
        """핑 하나를 `hold_ms` 만큼(최대 `_PING_HOLD_MAX_S`) 붙잡고 한 줄 남긴다. 숫자가 아니거나 0 이하면 바로 돌아간다."""
        valid = isinstance(hold_ms, int | float) and not isinstance(hold_ms, bool) and hold_ms > 0
        logger.info(
            "%s ping",
            self.event_prefix,
            extra={
                "_obs": {
                    "event": f"{self.event_prefix}_ping",
                    "log_group": "system",
                    "payload": {"hold_ms": hold_ms if valid else 0},
                }
            },
        )
        if valid:
            time.sleep(min(hold_ms / 1000, _PING_HOLD_MAX_S))

    async def handle_and_drain(self, records: list[dict], context: Any) -> dict:
        """넘겨받은 묶음을 처리해 실패 목록을 만든 뒤, 켜져 있으면 큐가 빌 때까지 이어 받아 처리한다.

        돌려주는 실패 목록은 넘겨받은 묶음 것뿐이다 — 이어 받은 메시지는 이 함수가 직접 지운다.
        """
        result = await self.handle_batch(records)
        if self.self_receive:
            await self.drain(records, context)
        return result

    async def drain(self, records: list[dict], context: Any) -> None:
        """남은 시간이 여유보다 많은 동안 같은 큐에서 받아 처리하고, 성공한 것만 지운다. 끝에 한 줄 남긴다."""
        arn = records[0].get("eventSourceARN") if records else None
        queue_url = queue_url_from_arn(arn, Settings().sqs_endpoint_url) if arn else None
        remaining = getattr(context, "get_remaining_time_in_millis", None)
        if queue_url is None or remaining is None:
            return
        batch_size = self.self_receive_batch
        received = failed = iterations = 0
        stop = "queue_empty"
        while True:
            if remaining() <= self.self_receive_margin_ms:
                stop = "low_time"
                break
            try:
                response = self.client().receive_message(
                    QueueUrl=queue_url,
                    MaxNumberOfMessages=batch_size,
                    WaitTimeSeconds=0,
                    AttributeNames=["All"],
                    MessageAttributeNames=["All"],
                )
            except Exception:
                logger.exception("%s self receive failed", self.event_prefix)
                stop = "receive_error"
                break
            messages = response.get("Messages") or []
            if not messages:
                break
            iterations += 1
            done: list[dict] = []
            for message in messages:
                record = _record_from_message(message, arn)
                received += 1
                if await self.handle_one(record, source="self"):
                    done.append({"Id": str(len(done)), "ReceiptHandle": message["ReceiptHandle"]})
                else:
                    failed += 1
            if done:
                self.delete(queue_url, done)
        logger.info(
            "%s self receive finished",
            self.event_prefix,
            extra={
                "_obs": {
                    "event": f"{self.event_prefix}_self_receive_done",
                    "log_group": "control",
                    "payload": {
                        "queue": arn.rsplit(":", 1)[-1],
                        "received": received,
                        "failed": failed,
                        "iterations": iterations,
                        "stop": stop,
                    },
                }
            },
        )

    def client(self) -> Any:
        """이어 받기용 SQS 클라이언트. 실행 환경마다 처음 필요할 때 한 번 만든다."""
        if self.sqs_client is None:
            settings = Settings()
            self.sqs_client = make_sqs_client(
                endpoint_url=settings.sqs_endpoint_url, region=settings.aws_region
            )
        return self.sqs_client

    def delete(self, queue_url: str, entries: list[dict]) -> None:
        """처리를 끝낸 메시지를 묶음으로 지운다. 못 지우면 남겨 두고(다시 나온다) 한 줄 남긴다."""
        try:
            response = self.client().delete_message_batch(QueueUrl=queue_url, Entries=entries)
        except Exception:
            logger.exception("%s self receive delete failed", self.event_prefix)
            return
        if response.get("Failed"):
            logger.error("%s self receive delete partly failed: %s", self.event_prefix, response["Failed"])

    async def handle_batch(self, records: list[dict]) -> dict:
        """메시지를 차례로 처리한다. 하나가 실패해도 나머지는 처리하고, 실패한 것만 모아 돌려준다."""
        failures = [record["messageId"] for record in records if not await self.handle_one(record)]
        return {"batchItemFailures": [{"itemIdentifier": message_id} for message_id in failures]}

    async def handle_one(self, record: dict, source: str = "mapping") -> bool:
        """메시지 하나를 읽어 핸들러에 넘긴다. 핸들러가 끝냈으면 참.

        시작 줄(`<앞머리>_message_received`)과 끝 줄(`<앞머리>_message_done`)을 하나씩 남긴다. 끝 줄은
        읽기 실패 · 핸들러 실패에도 남는다. `source` 는 매핑이 준 것(`mapping`)인지 직접 받은 것(`self`)인지다.
        """
        started_at_ms = int(time.time() * 1000)
        attributes = record.get("attributes", {})
        sent_at_ms = _epoch_ms(attributes.get("SentTimestamp"))
        first_received_at_ms = _epoch_ms(attributes.get("ApproximateFirstReceiveTimestamp"))
        timing = {
            "message_id": record["messageId"],
            "source": source,
            # ARN 의 끝 칸이 큐 이름이다(arn:aws:sqs:<지역>:<계정>:<큐>).
            "queue": record["eventSourceARN"].rsplit(":", 1)[-1] if "eventSourceARN" in record else None,
            "received_count": int(attributes.get("ApproximateReceiveCount", 0)),
            "sent_at": _utc_iso(sent_at_ms),
            "sent_at_ms": sent_at_ms,
            "first_received_at": _utc_iso(first_received_at_ms),
            "first_received_at_ms": first_received_at_ms,
            "started_at": _utc_iso(started_at_ms),
            "started_at_ms": started_at_ms,
        }
        ok = False
        try:
            ok = await self.process(record["body"], timing)
            return ok
        finally:
            self.log_done(timing, ok)

    async def process(self, body: str, timing: dict) -> bool:
        """본문을 읽어 시작 줄을 남기고 핸들러에 넘긴다. 읽은 작업의 종류 · 틱 정보를 `timing` 에 더한다."""
        message_id = timing["message_id"]
        received_count = timing["received_count"]
        try:
            job = self.parse(body)
        except ValueError as exc:
            self.log_received(timing)
            # 본문을 못 읽는 것은 넣는 쪽의 버그다. 남겨서 DLQ 로 보낸다(consumer 와 같다).
            logger.error(
                "%s job envelope unreadable: %s",
                self.event_prefix,
                exc,
                extra={
                    "_obs": {
                        "event": f"{self.event_prefix}_job_invalid",
                        "log_group": "control",
                        "payload": {
                            "message_id": message_id,
                            "received_count": received_count,
                            "error_type": type(exc).__name__,
                        },
                    }
                },
            )
            return False
        timing["kind"] = getattr(job, "kind", type(job).__name__)
        for key in _JOB_KEYS:
            value = getattr(job, key, None)
            if value is not None:
                timing[key] = value.isoformat() if isinstance(value, datetime) else value
        self.log_received(timing)
        try:
            # 메시지 하나가 트레이스 하나다. 이름에 종류를 실어 경로별로 가른다.
            with tracing.span(
                f"lambda.{self.event_prefix}.{timing['kind']}",
                {"messaging.message.id": message_id, "messaging.destination.name": timing["queue"]},
                count_queries=True,
            ):
                await self.handle(job)
        except Exception as exc:
            logger.error(
                "%s job failed: %s",
                self.event_prefix,
                exc,
                extra={
                    "_obs": {
                        "event": f"{self.event_prefix}_job_failed",
                        "log_group": "control",
                        "payload": {
                            "message_id": message_id,
                            "received_count": received_count,
                            "kind": timing["kind"],
                            "error_type": type(exc).__name__,
                        },
                    }
                },
            )
            return False
        return True

    def log_received(self, timing: dict) -> None:
        """메시지 하나의 시작 줄을 남긴다. 큐가 받은 시각 · 처음 꺼내진 시각 · 처리를 시작한 시각을 싣는다."""
        logger.info(
            "%s message received",
            self.event_prefix,
            extra={
                "_obs": {
                    "event": f"{self.event_prefix}_message_received",
                    "log_group": "control",
                    "payload": timing,
                }
            },
        )

    def log_done(self, timing: dict, ok: bool) -> None:
        """메시지 하나의 끝 줄을 남긴다. 버킷 메시지면 버킷 완료, 자동 명령 묶음이면 제어 명령 완료 시각이다."""
        finished_at_ms = int(time.time() * 1000)
        done = {
            "message_id": timing["message_id"],
            "queue": timing["queue"],
            "source": timing["source"],
            "ok": ok,
            "started_at": timing["started_at"],
            "started_at_ms": timing["started_at_ms"],
            "finished_at": _utc_iso(finished_at_ms),
            "finished_at_ms": finished_at_ms,
            "duration_ms": finished_at_ms - timing["started_at_ms"],
        }
        for key in ("kind", *_JOB_KEYS):
            if key in timing:
                done[key] = timing[key]
        logger.info(
            "%s message done",
            self.event_prefix,
            extra={
                "_obs": {
                    "event": f"{self.event_prefix}_message_done",
                    "log_group": "control",
                    "payload": done,
                }
            },
        )


def _epoch_ms(value: str | None) -> int | None:
    """SQS 속성의 밀리초 문자열을 정수로. 없으면 None."""
    return None if value is None else int(value)


def _utc_iso(epoch_ms: int | None) -> str | None:
    """밀리초 시각을 밀리초까지의 UTC ISO 문자열로. 없으면 None."""
    if epoch_ms is None:
        return None
    # 초와 밀리초를 정수로 따로 넣어 부동소수 반올림을 거치지 않는다.
    at = datetime.fromtimestamp(epoch_ms // 1000, UTC).replace(microsecond=epoch_ms % 1000 * 1000)
    return at.isoformat(timespec="milliseconds")


def queue_url_from_arn(arn: str, endpoint_url: str = "") -> str | None:
    """`arn:aws:sqs:<지역>:<계정>:<큐>` 에서 큐 주소를 만든다. 모양이 아니면 None.

    `endpoint_url` 이 있으면(ElasticMQ · 별도 엔드포인트) `<주소>/<계정>/<큐>`, 없으면 실제 SQS 주소다.
    """
    parts = arn.split(":")
    if len(parts) != 6 or parts[:3] != ["arn", "aws", "sqs"] or not all(parts[3:]):
        return None
    region, account, name = parts[3:]
    if endpoint_url:
        return f"{endpoint_url.rstrip('/')}/{account}/{name}"
    return f"https://sqs.{region}.amazonaws.com/{account}/{name}"


def _record_from_message(message: dict, arn: str) -> dict:
    """`receive_message` 의 메시지를 이벤트 소스 매핑이 주는 레코드 모양으로 맞춘다."""
    return {
        "messageId": message["MessageId"],
        "receiptHandle": message["ReceiptHandle"],
        "body": message["Body"],
        "attributes": message.get("Attributes", {}),
        "messageAttributes": message.get("MessageAttributes", {}),
        "md5OfBody": message.get("MD5OfBody"),
        "eventSource": "aws:sqs",
        "eventSourceARN": arn,
    }
