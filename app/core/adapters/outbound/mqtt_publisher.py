import json
import logging

import aiomqtt

from app.common.constants import MQTT_TOPIC_COMMANDS_TEMPLATE
from app.common.error import AppException, InfraErrorCode
from app.common.mac import topic_hub_id
from app.core.ports.models import CommandEnvelope
from app.core.ports.message_broker import CommandPublisher

logger = logging.getLogger(__name__)

# TG-209 Part B: 명령은 QoS1로 발행한다. 허브는 durable session(clean_session=False)
# + QoS1 구독이므로, 서버가 QoS1로 내면 허브 offline 중에도 브로커가 durable 큐에
# 담아 재접속 시 재전달한다. retain은 False 유지 — retained면 신규 구독자마다 마지막
# 명령이 재실행되는 사고가 난다.
_COMMAND_QOS = 1
# QoS1은 PUBACK을 기다린다. 브로커가 죽거나 응답 없으면 무한 대기 위험 → 유한 timeout.
# 초과 시 aiomqtt가 MqttError를 던지고, 아래 재시도/예외 전파 로직이 흡수한다.
_PUBLISH_TIMEOUT_S = 10.0


class MqttPublisher(CommandPublisher):

    def __init__(
        self, broker_host: str = "localhost", broker_port: int = 1883
    ) -> None:
        self.broker_host = broker_host
        self.broker_port = broker_port
        self._client: aiomqtt.Client | None = None

    async def connect(self) -> None:
        self._client = aiomqtt.Client(self.broker_host, self.broker_port)
        await self._client.__aenter__()

    async def disconnect(self) -> None:
        if self._client:
            await self._client.__aexit__(None, None, None)
            self._client = None

    async def _reconnect(self) -> None:
        """기존 클라이언트를 폐기(__aexit__, 예외 무시)하고 새로 연결한다."""
        old_client, self._client = self._client, None
        if old_client is not None:
            try:
                await old_client.__aexit__(None, None, None)
            except Exception:  # noqa: BLE001 — 죽은 세션 정리 실패는 무시
                logger.warning("mqtt dead-session cleanup failed", extra={"_obs": {
                    "event": "mqtt_client_exit_failed", "log_group": "system",
                    "payload": {"broker_host": self.broker_host},
                }})
        await self.connect()

    async def publish_commands(self, envelope: CommandEnvelope) -> None:
        # envelope.hub_id는 canonical MAC → 펌웨어 토픽 형식(콜론 없는 소문자)으로 변환
        topic = MQTT_TOPIC_COMMANDS_TEMPLATE.format(hub_id=topic_hub_id(envelope.hub_id))
        payload = json.dumps(
            {"commands": [cmd.model_dump() for cmd in envelope.commands]}
        )

        # BE10: 미연결 상태도 즉시 실패 대신 재연결 시도로 흡수한다.
        # 모든 호출처(manual_control은 FAILED 전환, device_router 등은 에러 응답)가
        # '발행 실패' 자체만 구분하므로 자가 복구가 의미를 깨지 않는다.
        # 단, 재연결까지 실패하면 기존 MQTT_NOT_CONNECTED(503) 의미를 유지한다.
        if self._client is None:
            try:
                await self._reconnect()
            except Exception as exc:
                logger.warning(
                    "mqtt reconnect failed (not connected): %s", exc,
                    extra={"_obs": {
                        "event": "mqtt_publish_failed",
                        "log_group": "system",
                        "payload": {
                            "hub_id": envelope.hub_id,
                            "topic": topic,
                            "command_count": len(envelope.commands),
                            "retry": 0,
                            "error_type": type(exc).__name__,
                        },
                    }},
                )
                raise AppException(InfraErrorCode.MQTT_NOT_CONNECTED) from exc
            await self._client.publish(
                topic, payload, qos=_COMMAND_QOS, timeout=_PUBLISH_TIMEOUT_S
            )
            return

        try:
            await self._client.publish(
                topic, payload, qos=_COMMAND_QOS, timeout=_PUBLISH_TIMEOUT_S
            )
        except Exception as exc:
            # 브로커 재시작 등으로 세션이 죽은 경우 — 재연결 후 1회만 재시도.
            # 재연결/재시도 실패는 예외 전파 (기존 FAILED 경로 보존).
            logger.warning("mqtt publish failed, reconnecting and retrying once: %s", exc)
            try:
                await self._reconnect()
                await self._client.publish(
                    topic, payload, qos=_COMMAND_QOS, timeout=_PUBLISH_TIMEOUT_S
                )
            except Exception as exc2:
                logger.exception(
                    "mqtt publish retry exhausted (hub=%s topic=%s)",
                    envelope.hub_id, topic,
                    extra={"_obs": {
                        "event": "mqtt_publish_failed",
                        "log_group": "control",
                        "payload": {
                            "hub_id": envelope.hub_id,
                            "topic": topic,
                            "command_count": len(envelope.commands),
                            "retry": 1,
                            "error_type": type(exc2).__name__,
                        },
                    }},
                )
                raise
