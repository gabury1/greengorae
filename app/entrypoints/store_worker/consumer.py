"""저장 워커 · 큐 consumer — 보고 큐에서 꺼내 원문을 가르고, usecase 가 끝난 뒤에만 지운다.

HTTP 라우터와 같은 자리(밖에서 안으로 부르는 쪽)다. 큐를 다루는 일과 펌웨어 전송 형식
(`type` 필드 · 허브 MAC · 소문자 `node_id`)을 아는 것은 여기뿐이고, 차례는 usecase 가 진다.
가르는 판정과 수신 로그는 옛 구독기(`adapters/inbound/mqtt_subscriber.py:_route_message`)와 같다.
"""

import json
import logging

from app.entrypoints.store_worker.store_report_batch_usecase import (
    AckItem,
    IngestBatch,
    StoreReportBatchUsecase,
    WhitelistItem,
)
from app.core.domain.models.device.values.mac_address import MacAddress
from app.core.ports.contracts.queue_message import ReportBatch, ReportItem
from app.core.ports.contracts.sensor_report import SensorReport
from app.core.ports.external.message_queue import MessageQueue

logger = logging.getLogger(__name__)

# hub_status 로그에 싣는 필드. 옛 구독기와 같다.
_HUB_STATUS_FIELDS = (
    "free_heap",
    "uptime_ms",
    "wifi_rssi",
    "ble_connected",
    "pending_slots",
    "pending_commands",
    "mqtt_connected",
)


class SqsReportConsumer:
    def __init__(
        self,
        queue: MessageQueue,
        usecase: StoreReportBatchUsecase,
        *,
        receive_max: int,
        wait_seconds: int,
    ):
        self.queue = queue
        self.usecase = usecase
        self.receive_max = receive_max
        self.wait_seconds = wait_seconds

    def run_once(self) -> None:
        """한 바퀴 — 꺼내기 → 가르기 → usecase → 지우기.

        1. 최대 `receive_max` 통을 꺼낸다. 비었으면 끝
        2. 통마다 봉투(`ReportBatch`)를 연다. 못 열면(모르는 `v` · 깨진 JSON) 그 통은 지우지
           않는다 — 수신 쪽 버그라 지우면 잃고, 남겨 두면 받은 횟수가 차서 DLQ 로 간다
        3. 원문마다 종류를 가른다(`_split`). 원문이 깨진 것은 로그 뒤 버린다 — 다시 받아도
           깨져 있으니 통은 지운다
        4. usecase 에 묶음 하나로 넘긴다. **예외가 나면 아무것도 지우지 않는다**(C1)
        5. 봉투를 연 통을 지운다
        """
        # 1
        messages = self.queue.dequeue(self.receive_max, self.wait_seconds)
        if not messages:
            return

        # 2 · 3
        handles: list[str] = []
        batch = IngestBatch(hub_statuses=[], whitelists=[], reports=[], acks=[])
        for message in messages:
            try:
                envelope = ReportBatch.from_json(message.body)
            except ValueError as exc:
                logger.error(
                    "report batch envelope unreadable: %s",
                    exc,
                    extra={
                        "_obs": {
                            "event": "report_batch_invalid",
                            "log_group": "system",
                            "payload": {
                                "received_count": message.received_count,
                                "error_type": type(exc).__name__,
                            },
                        }
                    },
                )
                continue
            handles.append(message.handle)
            for item in envelope.items:
                self._split(item, batch)

        # 4 · 5
        if not handles:
            return
        self.usecase.execute(batch)
        self.queue.complete(handles)

    def _split(self, item: ReportItem, batch: IngestBatch) -> None:
        """원문 하나를 hub_status(+ whitelist) · ACK · 보고 중 하나로 묶음에 싣는다.

        깨진 원문(JSON 아님 · 필수 필드 없음)은 `mqtt_message_error` 로 남기고 버린다.
        """
        hub_id = None
        # 실패 로그의 갈래 라벨. 옛 구독기와 같은 값 집합이다(on_report · on_hub_status · on_ack).
        callback_label = "on_report"
        try:
            hub_id = MacAddress(value=item.hub_mac).value
            data: dict = json.loads(item.raw)

            if data.get("type") == "hub_status":
                callback_label = "on_hub_status"
                node_info: dict = {"hub_id": hub_id}
                for field in _HUB_STATUS_FIELDS:
                    if data.get(field) is not None:
                        node_info[field] = data[field]
                logger.info(
                    "hub_status from %s: %s",
                    hub_id,
                    data,
                    extra={
                        "_obs": {
                            "event": "hub_status_received",
                            "log_group": "telemetry",
                            "payload": node_info,
                        }
                    },
                )
                batch.hub_statuses.append(hub_id)
                whitelist_report = data.get("whitelist")
                if whitelist_report is None:
                    return
                if isinstance(whitelist_report, dict):
                    batch.whitelists.append(
                        WhitelistItem(hub_mac=hub_id, report=whitelist_report, received_at=item.received_at)
                    )
                    return
                logger.warning(
                    "hub_status.whitelist가 object가 아니다: %r",
                    whitelist_report,
                    extra={
                        "_obs": {
                            "event": "hub_whitelist_report_invalid",
                            "log_group": "telemetry",
                            "payload": {"hub_id": hub_id, "type": type(whitelist_report).__name__},
                        }
                    },
                )
                return

            if data.get("type") == "cmd_ack":
                callback_label = "on_ack"
                cmd_id = data.get("cmd_id", 0)
                success = bool(data.get("success", False))
                logger.info(
                    "mqtt ack from %s",
                    hub_id,
                    extra={
                        "_obs": {
                            "event": "mqtt_ack_received",
                            "log_group": "control",
                            "payload": {"hub_id": hub_id, "cmd_id": cmd_id, "success": success},
                        }
                    },
                )
                batch.acks.append(AckItem(hub_mac=hub_id, cmd_id=cmd_id, success=success))
                return

            # 그 밖은 센서 보고. 펌웨어는 node_id 를 소문자 + 콜론으로 보낸다. MAC 이 아니면
            # 값객체가 거부해 아래 except 로 간다.
            if "node_id" in data:
                data = {**data, "node_id": MacAddress(value=data["node_id"]).value}
            batch.reports.append(SensorReport.from_mqtt_payload(hub_id, data))
        except Exception as exc:
            logger.error(
                "mqtt parse error: %s",
                exc,
                extra={
                    "_obs": {
                        "event": "mqtt_message_error",
                        "log_group": "system",
                        "payload": {
                            # 큐를 거친 원문에는 토픽이 없다. 허브 MAC 이 그 자리를 대신한다.
                            "topic": None,
                            "hub_id": hub_id,
                            "callback": callback_label,
                            "error_type": type(exc).__name__,
                        },
                    }
                },
            )
