"""수신 프로세스의 조립 — 큐 어댑터 · 묶음 전송기 · 구독기를 잇는다."""

from app.common.config import Settings
from app.core.adapters.outbound.queue.sqs_message_queue import SqsMessageQueue, make_sqs_client
from app.entrypoints.receiver.forwarder import ReportBatchForwarder
from app.entrypoints.receiver.subscriber import PahoReportSubscriber


def build(settings: Settings) -> tuple[PahoReportSubscriber, ReportBatchForwarder]:
    """설정에서 구독기와 전송기 한 쌍을 세운다. 브로커에도 큐에도 아직 붙지 않는다.

    셋만 잇는다 — 저장소 · 엔진 · 조립기(`container`)는 수신 프로세스에 올라오지 않는다(W7,
    import-linter 계약 「수신 진입점은 DB·조립기를 모른다」). SQS 클라이언트의 읽기 상한은 기본(5초)
    그대로다 — 수신은 넣기만 하고 long poll 로 기다리지 않는다.

    Args:
        settings: 브로커 주소 · 큐 URL · 리전 · 수신 client id · 공유 그룹 · 묶음 상한을 읽을 설정.

    Returns:
        `(subscriber, forwarder)`. 구독기의 `on_report` 가 전송기의 `add` 다.

    Raises:
        ValueError: `report_queue_url` 이 비어 있으면. 첫 flush 에서야 알게 되지 않도록 뜨자마자 멈춘다.
    """
    if not settings.report_queue_url:
        raise ValueError("TEMPIO_REPORT_QUEUE_URL 이 비어 있다")
    client = make_sqs_client(endpoint_url=settings.sqs_endpoint_url, region=settings.aws_region)
    queue = SqsMessageQueue(client=client, queue_url=settings.report_queue_url)
    forwarder = ReportBatchForwarder(
        queue,
        max_items=settings.receiver_batch_max,
        max_bytes=settings.receiver_batch_max_bytes,
        max_wait_seconds=settings.receiver_batch_ms / 1000,
        log_flushes=settings.throughput_log_enabled,
    )
    subscriber = PahoReportSubscriber(
        host=settings.mqtt_broker_host,
        port=settings.mqtt_broker_port,
        client_id=settings.receiver_client_id,
        share_group=settings.receiver_share_group,
        on_report=forwarder.add,
    )
    return subscriber, forwarder
