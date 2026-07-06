import asyncio
import json
import logging
from typing import Callable

import aiomqtt

from app.common.constants import MQTT_TOPIC_REPORT_PATTERN
from app.common.mac import canonical_mac
from app.core.ports.models import SensorReport

logger = logging.getLogger(__name__)


class MqttSubscriber:

    def __init__(
        self, broker_host: str = "localhost", broker_port: int = 1883
    ) -> None:
        self.broker_host = broker_host
        self.broker_port = broker_port
        self._callback: Callable[[SensorReport], None] | None = None
        self._ack_callback: Callable[[str, int, bool], None] | None = None

    def on_report(self, callback: Callable[[SensorReport], None]) -> None:
        self._callback = callback

    def on_ack(self, callback: Callable[[str, int, bool], None]) -> None:
        self._ack_callback = callback

    async def run(self) -> None:
        while True:
            try:
                async with aiomqtt.Client(
                    self.broker_host, self.broker_port
                ) as client:
                    await client.subscribe(MQTT_TOPIC_REPORT_PATTERN)
                    logger.info("mqtt connected, subscribed to %s", MQTT_TOPIC_REPORT_PATTERN)
                    async for message in client.messages:
                        hub_id = None
                        try:
                            parts = str(message.topic).split("/")
                            if len(parts) != 3:
                                continue
                            # 펌웨어는 토픽에 콜론 없는 소문자 hub_id를 사용 (hub_id.cpp)
                            # → canonical MAC으로 정규화
                            hub_id = canonical_mac(parts[1])

                            data: dict = json.loads(
                                message.payload.decode()
                            )

                            if data.get("type") == "hub_status":
                                _node_info: dict = {"hub_id": hub_id}
                                if data.get("free_heap") is not None:
                                    _node_info["free_heap"] = data["free_heap"]
                                if data.get("uptime_ms") is not None:
                                    _node_info["uptime_ms"] = data["uptime_ms"]
                                if data.get("wifi_rssi") is not None:
                                    _node_info["wifi_rssi"] = data["wifi_rssi"]
                                logger.info("hub_status from %s: %s", hub_id, data, extra={"_obs": {
                                    "event": "hub_status_received", "log_group": "telemetry",
                                    "payload": _node_info,
                                }})
                                continue

                            if data.get("type") == "cmd_ack":
                                _cmd_id = data.get("cmd_id", 0)
                                _success = bool(data.get("success", False))
                                logger.info("mqtt ack from %s", hub_id, extra={"_obs": {
                                    "event": "mqtt_ack_received", "log_group": "control",
                                    "payload": {"hub_id": hub_id, "cmd_id": _cmd_id, "success": _success},
                                }})
                                if self._ack_callback:
                                    await asyncio.to_thread(
                                        self._ack_callback,
                                        hub_id,
                                        _cmd_id,
                                        _success,
                                    )
                                continue

                            # 펌웨어는 payload의 node_id를 소문자+콜론으로 전송 (ble_data.cpp)
                            # → canonical MAC으로 정규화 후 from_mqtt_payload 호출
                            if "node_id" in data:
                                data = {**data, "node_id": canonical_mac(data["node_id"])}
                            report = SensorReport.from_mqtt_payload(hub_id, data)

                            if self._callback:
                                await asyncio.to_thread(
                                    self._callback, report
                                )
                        except Exception as e:
                            logger.error("mqtt parse error: %s", e, extra={"_obs": {
                                "event": "mqtt_message_error", "log_group": "system",
                                "payload": {
                                    "topic": str(message.topic),
                                    "hub_id": hub_id,
                                    "callback": "on_report",
                                    "error_type": type(e).__name__,
                                },
                            }})
            except aiomqtt.MqttError as e:
                logger.warning("mqtt connection lost: %s, reconnecting in 5s...", e, extra={"_obs": {
                    "event": "mqtt_connection_lost", "log_group": "system",
                    "payload": {
                        "broker_host": self.broker_host,
                        "reconnect_delay_ms": 5000,
                    },
                }})
                await asyncio.sleep(5)
