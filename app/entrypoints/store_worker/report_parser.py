"""저장 워커 · 원문 파서 — 큐에서 꺼낸 원문을 종류별로 갈라 usecase 가 받는 묶음으로 만든다.

펌웨어 전송 형식(`type` 필드 · 허브 MAC · 소문자 `node_id`)을 아는 것은 여기뿐이다.
가르는 판정과 수신 로그는 옛 구독기(`adapters/inbound/mqtt_subscriber.py:_route_message`)와 같다.
"""

import json
import logging
from datetime import datetime

from app.core.domain.models.device.values.mac_address import MacAddress
from app.core.ports.contracts.queue_message import ReportItem
from app.core.ports.contracts.sensor_report import SensorReport
from app.entrypoints.store_worker.store_report_batch_usecase import (
    AckItem,
    IngestBatch,
    WhitelistItem,
)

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


# 명령 번호는 허브가 돌려준 16비트 수다. 0 은 번호가 빠진 ACK 이고 옛 구독기와 같이 그대로 넘긴다.
_CMD_ID_MAX = 65535


class ReportParser:
    def parse(self, items: list[ReportItem]) -> IngestBatch:
        """원문들을 hub_status(+ whitelist) · ACK · 센서 보고로 갈라 묶음 하나로 만든다.

        깨진 원문(JSON 아님 · 필수 필드 없음 · MAC 아님)은 `mqtt_message_error` 로 남기고 버린다.
        나머지 원문은 계속 간다.
        """
        batch = IngestBatch(hub_statuses=[], whitelists=[], reports=[], acks=[])
        for item in items:
            hub_id = None
            # 실패 로그의 갈래 라벨. 옛 구독기와 같은 값 집합이다(on_report · on_hub_status · on_ack).
            callback_label = "on_report"
            try:
                hub_id = MacAddress(value=item.hub_mac).value
                data: dict = json.loads(item.raw)

                if data.get("type") == "hub_status":
                    callback_label = "on_hub_status"
                    whitelist = self._hub_status(hub_id, data, item.received_at)
                    batch.hub_statuses.append(hub_id)
                    if whitelist is not None:
                        batch.whitelists.append(whitelist)
                elif data.get("type") == "cmd_ack":
                    callback_label = "on_ack"
                    batch.acks.append(self._cmd_ack(hub_id, data))
                else:
                    batch.reports.append(self._sensor_report(hub_id, data, item.received_at))
            except Exception as exc:
                self._log_parse_error(hub_id, callback_label, exc)
        return batch

    def _hub_status(self, hub_id: str, data: dict, received_at: datetime) -> WhitelistItem | None:
        """수신 로그를 남기고, 함께 실려 온 whitelist 가 object 면 돌려준다."""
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

        whitelist_report = data.get("whitelist")
        if whitelist_report is None:
            return None
        if isinstance(whitelist_report, dict):
            return WhitelistItem(hub_mac=hub_id, report=whitelist_report, received_at=received_at)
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
        return None

    def _cmd_ack(self, hub_id: str, data: dict) -> AckItem:
        cmd_id = data.get("cmd_id", 0)
        # 번호가 아닌 값은 DB 가 받지 않아 같은 묶음의 다른 저장까지 다시 돌게 한다. 여기서 버린다.
        # bool 은 int 의 하위 형이라 따로 막는다.
        if isinstance(cmd_id, bool) or not isinstance(cmd_id, int) or not 0 <= cmd_id <= _CMD_ID_MAX:
            raise ValueError(f"cmd_id 가 명령 번호가 아니다: {cmd_id!r}")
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
        return AckItem(hub_mac=hub_id, cmd_id=cmd_id, success=success)

    def _sensor_report(self, hub_id: str, data: dict, received_at: datetime) -> SensorReport:
        # 펌웨어는 node_id 를 소문자 + 콜론으로 보낸다. MAC 이 아니면 값객체가 거부해
        # `parse` 의 except 로 간다. `data` 는 `parse` 가 방금 연 사본이라 고쳐 써도 된다.
        if "node_id" in data:
            data["node_id"] = MacAddress(value=data["node_id"]).value
        return SensorReport.from_mqtt_payload(hub_id, data, received_at=received_at)

    def _log_parse_error(self, hub_id: str | None, callback_label: str, exc: Exception) -> None:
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
