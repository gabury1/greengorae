# ══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Adapters · Outbound(driven)   [폴더: adapters/outbound/messaging]
# 왜 이 레이어인가: CommandPublisher 포트를 실제 MQTT 인프라(aiomqtt)로 '구현'한다.
#   도메인/애플리케이션이 정의한 발행 계약을 브로커 연결·QoS1 발행·재연결/재시도라는
#   구체 기술로 번역하는, 안→바깥으로 나가는 문이다. 자기 비즈니스 규칙은 없고
#   순수 인프라 관심사(세션 durability, PUBACK timeout, retain 정책)만 담당한다.
# 의존 규칙: 어댑터는 안(ports/domain)을 향할 수 있고, 인프라 SDK(aiomqtt) 의존은
#   이 레이어의 정당한 몫. 단 도메인/애플리케이션 코드는 이 구체 클래스를 직접 import하면
#   안 되고 반드시 CommandPublisher 포트를 통해서만 이 어댑터를 받는다(의존성 역전).
# 경계 점검: ✅ import는 app.common(크로스커팅), app.core.ports.*(계약·모델),
#   aiomqtt(인프라)뿐 — application/adapters의 다른 구체 모듈을 역참조하지 않는다.
#   CommandPublisher를 상속해 포트 계약을 준수하며, 화살표가 바깥→안으로만 향한다.
# ═══════════════════════════════════════════════════════
"""허브로 에어컨 제어 명령을 내보내는 MQTT 발행 어댑터.

목적: CommandPublisher 포트의 MQTT 구현체. CommandEnvelope(대상 허브 + 명령 목록)를
받아 펌웨어가 구독하는 토픽으로 QoS1 발행한다.
핵심책임: (1) aiomqtt 클라이언트 생명주기(connect/disconnect/재연결) 관리,
(2) canonical MAC → 펌웨어 토픽 변환 및 payload 직렬화, (3) 미연결·죽은 세션에 대한
자가 복구(재연결 후 1회 재시도)와 그마저 실패 시 인프라 예외 전파.
주요 협력자: app.core.ports.message_broker.CommandPublisher(구현 대상 포트),
app.core.ports.models.CommandEnvelope(입력 값객체), app.common(토픽 템플릿·MAC 변환·
AppException/InfraErrorCode), 외부 aiomqtt(MQTT 브로커).
"""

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
    def __init__(self, broker_host: str = "localhost", broker_port: int = 1883) -> None:
        self.broker_host = broker_host
        self.broker_port = broker_port
        self._client: aiomqtt.Client | None = None

    async def connect(self) -> None:
        # aiomqtt.Client는 async context manager라 __aenter__로 세션을 연다.
        # 여기선 컨텍스트 블록이 아니라 어댑터 수명 동안 열어두므로 수동 진입.
        self._client = aiomqtt.Client(self.broker_host, self.broker_port)
        await self._client.__aenter__()

    async def disconnect(self) -> None:
        if self._client:
            await self._client.__aexit__(None, None, None)
            self._client = None

    async def _reconnect(self) -> None:
        """기존 클라이언트를 폐기(__aexit__, 예외 무시)하고 새로 연결한다."""
        # 폐기 실패가 새 연결을 막지 않도록, 참조를 먼저 떼고(None) 정리를 시도한다.
        old_client, self._client = self._client, None
        if old_client is not None:
            try:
                await old_client.__aexit__(None, None, None)
            except Exception:  # noqa: BLE001 — 죽은 세션 정리 실패는 무시
                logger.warning(
                    "mqtt dead-session cleanup failed",
                    extra={
                        "_obs": {
                            "event": "mqtt_client_exit_failed",
                            "log_group": "system",
                            "payload": {"broker_host": self.broker_host},
                        }
                    },
                )
        await self.connect()

    async def publish_commands(self, envelope: CommandEnvelope) -> None:
        # envelope.hub_id는 canonical MAC → 펌웨어 토픽 형식(콜론 없는 소문자)으로 변환
        topic = MQTT_TOPIC_COMMANDS_TEMPLATE.format(hub_id=topic_hub_id(envelope.hub_id))
        payload = json.dumps({"commands": [cmd.model_dump() for cmd in envelope.commands]})

        # BE10: 미연결 상태도 즉시 실패 대신 재연결 시도로 흡수한다.
        # 모든 호출처(manual_control은 FAILED 전환, device_router 등은 에러 응답)가
        # '발행 실패' 자체만 구분하므로 자가 복구가 의미를 깨지 않는다.
        # 단, 재연결까지 실패하면 기존 MQTT_NOT_CONNECTED(503) 의미를 유지한다.
        if self._client is None:
            try:
                await self._reconnect()
            except Exception as exc:
                logger.warning(
                    "mqtt reconnect failed (not connected): %s",
                    exc,
                    extra={
                        "_obs": {
                            "event": "mqtt_publish_failed",
                            "log_group": "system",
                            "payload": {
                                "hub_id": envelope.hub_id,
                                "topic": topic,
                                "command_count": len(envelope.commands),
                                "retry": 0,
                                "error_type": type(exc).__name__,
                            },
                        }
                    },
                )
                # 인프라 실패를 포트 계약 위의 도메인 에러코드로 번역해 올린다.
                raise AppException(InfraErrorCode.MQTT_NOT_CONNECTED) from exc
            # 재연결 성공 시엔 그 자리에서 발행하고 종료 — 아래 정상 경로를 타지 않는다.
            await self._client.publish(topic, payload, qos=_COMMAND_QOS, timeout=_PUBLISH_TIMEOUT_S)
            return

        try:
            await self._client.publish(topic, payload, qos=_COMMAND_QOS, timeout=_PUBLISH_TIMEOUT_S)
        except Exception as exc:
            # 브로커 재시작 등으로 세션이 죽은 경우 — 재연결 후 1회만 재시도.
            # 재연결/재시도 실패는 예외 전파 (기존 FAILED 경로 보존).
            logger.warning("mqtt publish failed, reconnecting and retrying once: %s", exc)
            try:
                await self._reconnect()
                await self._client.publish(topic, payload, qos=_COMMAND_QOS, timeout=_PUBLISH_TIMEOUT_S)
            except Exception as exc2:
                # 2차 실패는 control 로그그룹으로 남긴다 — 1차 미연결(system)과 달리
                # 명령이 실제로 유실됐을 수 있는 제어 관점 사건이라 관측 채널을 구분한다.
                logger.exception(
                    "mqtt publish retry exhausted (hub=%s topic=%s)",
                    envelope.hub_id,
                    topic,
                    extra={
                        "_obs": {
                            "event": "mqtt_publish_failed",
                            "log_group": "control",
                            "payload": {
                                "hub_id": envelope.hub_id,
                                "topic": topic,
                                "command_count": len(envelope.commands),
                                "retry": 1,
                                "error_type": type(exc2).__name__,
                            },
                        }
                    },
                )
                raise
