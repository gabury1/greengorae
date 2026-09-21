"""허브로 에어컨 제어 명령·화이트리스트를 내보내는 MQTT 발행 어댑터.

목적: `CommandPublisher`·`HubWhitelistPublisher` 두 포트의 MQTT 구현체.
`CommandEnvelope`(대상 허브 + 명령 목록)와 `WhitelistReplaceMessage`(허브 화이트리스트
Replace 메시지)를 받아 펌웨어가 구독하는 **같은** 토픽으로 QoS1 발행한다 — 계약이 "같은
메시지에 `commands`·`whitelist` 가 같이 있으면 전체가 거절된다"고 못박아서, 봉투 키만
갈라 각자 다른 메시지로 보낸다(허브 화이트리스트 설계 §2.1·§8.1).
핵심책임: (1) aiomqtt 클라이언트 생명주기(connect/disconnect/재연결) 관리,
(2) canonical MAC → 펌웨어 토픽 변환 및 payload 직렬화, (3) 미연결·죽은 세션에 대한
자가 복구(재연결 후 1회 재시도)와 그마저 실패 시 인프라 예외 전파 — 이 본체
(`_publish_with_retry`)를 명령·화이트리스트 두 발행 메서드가 공유한다.
주요 협력자: app.core.ports.external.message_broker.CommandPublisher·HubWhitelistPublisher
(구현 대상 포트), app.core.ports.contracts.command.CommandEnvelope ·
app.core.ports.contracts.hub_whitelist.WhitelistReplaceMessage(입력 값객체),
app.common(토픽 템플릿·MAC 변환·AppException/InfraErrorCode), 외부 aiomqtt(MQTT 브로커).
"""

import json
import logging

import aiomqtt

from app.common.constants import MQTT_TOPIC_COMMANDS_TEMPLATE
from app.common.error import AppException, InfraErrorCode
from app.common.mac import topic_hub_id
from app.core.ports.contracts.command import CommandEnvelope
from app.core.ports.contracts.hub_whitelist import WhitelistReplaceMessage
from app.core.ports.external.message_broker import CommandPublisher, HubWhitelistPublisher

logger = logging.getLogger(__name__)

# TG-209 Part B: 명령은 QoS1로 발행한다. 허브는 durable session(clean_session=False)
# + QoS1 구독이므로, 서버가 QoS1로 내면 허브 offline 중에도 브로커가 durable 큐에
# 담아 재접속 시 재전달한다. retain은 False 유지 — retained면 신규 구독자마다 마지막
# 명령이 재실행되는 사고가 난다. 화이트리스트도 같은 토픽·같은 QoS 로 나가므로 이
# 상수를 그대로 공유한다.
_COMMAND_QOS = 1
# QoS1은 PUBACK을 기다린다. 브로커가 죽거나 응답 없으면 무한 대기 위험 → 유한 timeout.
# 초과 시 aiomqtt가 MqttError를 던지고, 아래 재시도/예외 전파 로직이 흡수한다.
_PUBLISH_TIMEOUT_S = 10.0
# 허브 수신 버퍼 크기(설계 §2.1) — **실제 MQTT PUBLISH 패킷** 전체가 이 안이어야 한다.
# 최악(12개 주소 · uint32 최댓값)도 이 안에 든다는 것을 단위 테스트가 실측으로 잰다.
_MAX_PACKET_BYTES = 1024


def _mqtt_remaining_length_byte_count(remaining_length: int) -> int:
    """MQTT 가변 길이 인코딩(Remaining Length)이 몇 바이트를 쓰는가.

    MQTT 3.1.1 §2.2.3 — 7비트씩 나눠 담고 최상위 비트를 "계속" 플래그로 쓴다. 그래서
    바이트 수 자체가 값에 따라 1~4로 갈린다(127 이하 1바이트, 16383 이하 2바이트, …).
    허브 화이트리스트 패킷은 어느 경우든 4바이트를 넘지 않는다(2^28 을 못 넘는다).
    """
    if remaining_length <= 127:
        return 1
    if remaining_length <= 16_383:
        return 2
    if remaining_length <= 2_097_151:
        return 3
    return 4


def _ensure_packet_fits(*, topic: str, payload: str) -> None:
    """화이트리스트 **패킷 전체**가 허브 수신 버퍼를 넘으면 발행 자체를 안 하고 거절한다.

    NOTE **2단계 검수 정정(#4).** 처음엔 "토픽+본문 바이트 합"만 쟀는데, 허브가 실제로
    받는 것은 MQTT PUBLISH 패킷 전체다 — 고정 헤더(1B) + Remaining Length 인코딩(1~4B,
    값에 따라 갈린다) + 토픽 길이 프리픽스(2B) + 토픽 + **패킷 식별자(2B, QoS1이라
    반드시 있다)** + 본문. 그 오버헤드(최소 8B)를 안 재면 실제로는 버퍼를 넘는 메시지를
    "통과"로 승인할 수 있다.

    `commands` 발행에는 이 가드가 없다(그쪽은 이 판의 범위 밖 — 설계 §2.1 크기 문단의
    "우선순위 낮음, W8→G6 범위" 판단을 그대로 유지한다). 화이트리스트만 여는 이유는
    이 판이 새로 여는 메시지 종류이고, 12개 상한이 그 크기를 계산 가능하게 만들기
    때문이다.
    """
    topic_bytes = len(topic.encode())
    payload_bytes = len(payload.encode())
    # 가변 헤더 = 토픽 길이 프리픽스(2B) + 토픽 + 패킷 식별자(2B, QoS>0 필수) + 본문.
    remaining_length = 2 + topic_bytes + 2 + payload_bytes
    packet_size = 1 + _mqtt_remaining_length_byte_count(remaining_length) + remaining_length
    if packet_size > _MAX_PACKET_BYTES:
        raise ValueError(
            f"화이트리스트 패킷이 허브 수신 버퍼({_MAX_PACKET_BYTES}B)를 넘는다: "
            f"{packet_size}B (고정헤더 1B + 길이필드 "
            f"{_mqtt_remaining_length_byte_count(remaining_length)}B + 가변헤더·본문 "
            f"{remaining_length}B = 토픽길이 2B + 토픽 {topic_bytes}B + 패킷ID 2B + 본문 "
            f"{payload_bytes}B)"
        )


class MqttPublisher(CommandPublisher, HubWhitelistPublisher):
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
            except Exception:
                # 죽은 세션 정리 실패는 무시 — 기록만 남기고 아래에서 새 연결을 만든다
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
        await self._publish_with_retry(
            topic=topic,
            payload=payload,
            log_ctx={"hub_id": envelope.hub_id, "command_count": len(envelope.commands)},
        )

    async def publish_hub_whitelist(self, *, hub_mac: str, message: WhitelistReplaceMessage) -> None:
        """화이트리스트 Replace 메시지 한 건을 발행한다(허브 화이트리스트 설계 §8.1).

        `commands` 와 **같은 토픽**을 쓰지만 봉투 키가 `whitelist` 라 별개 메시지다 —
        계약이 한 메시지에 둘이 같이 있으면 전체를 거절한다고 못박아서다. 재연결·재시도
        본체는 `publish_commands` 와 같은 `_publish_with_retry` 를 공유한다.

        Raises:
            ValueError: 패킷(토픽+본문)이 허브 수신 버퍼(1024B)를 넘으면 — 발행 자체를
                시도하지 않는다(`_ensure_packet_fits`).
        """
        topic = MQTT_TOPIC_COMMANDS_TEMPLATE.format(hub_id=topic_hub_id(hub_mac))
        # `separators=(",", ":")` — 공백 없이 compact 하게. 1024B 한도 안에서 공백은
        # 순수 낭비다.
        payload = json.dumps({"whitelist": message.model_dump()}, separators=(",", ":"))
        _ensure_packet_fits(topic=topic, payload=payload)
        await self._publish_with_retry(
            topic=topic,
            payload=payload,
            log_ctx={
                "hub_mac": hub_mac,
                "revision": message.revision,
                "address_count": len(message.addresses),
            },
        )

    async def _publish_with_retry(self, *, topic: str, payload: str, log_ctx: dict) -> None:
        """미연결·죽은 세션에 대한 자가 복구(재연결 후 1회 재시도) 본체.

        `publish_commands`·`publish_hub_whitelist` 가 공유한다 — 메시지 종류가 달라도
        "어떻게 보내는가"(재연결·재시도·로그)는 하나다. `log_ctx` 는 호출자가 자기
        메시지의 식별 정보(허브·건수·revision 등)를 실어 관측 로그에 얹는 자리다.
        """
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
                                **log_ctx,
                                "topic": topic,
                                "retry": 0,
                                "error_type": type(exc).__name__,
                            },
                        }
                    },
                )
                # 인프라 실패를 포트 계약 위의 도메인 에러코드로 번역해 올린다.
                raise AppException(InfraErrorCode.MQTT_NOT_CONNECTED) from exc
            # 재연결 성공 시엔 그 자리에서 발행하고 종료 — 아래 정상 경로를 타지 않는다.
            await self._client.publish(
                topic,
                payload,
                qos=_COMMAND_QOS,
                timeout=_PUBLISH_TIMEOUT_S,
            )
            return

        try:
            await self._client.publish(
                topic,
                payload,
                qos=_COMMAND_QOS,
                timeout=_PUBLISH_TIMEOUT_S,
            )
        except Exception as exc:
            # 브로커 재시작 등으로 세션이 죽은 경우 — 재연결 후 1회만 재시도.
            # 재연결/재시도 실패는 예외 전파 (기존 FAILED 경로 보존).
            logger.warning("mqtt publish failed, reconnecting and retrying once: %s", exc)
            try:
                await self._reconnect()
                await self._client.publish(
                    topic,
                    payload,
                    qos=_COMMAND_QOS,
                    timeout=_PUBLISH_TIMEOUT_S,
                )
            except Exception as exc2:
                # 2차 실패는 control 로그그룹으로 남긴다 — 1차 미연결(system)과 달리
                # 명령이 실제로 유실됐을 수 있는 제어 관점 사건이라 관측 채널을 구분한다.
                logger.exception(
                    "mqtt publish retry exhausted (topic=%s)",
                    topic,
                    extra={
                        "_obs": {
                            "event": "mqtt_publish_failed",
                            "log_group": "control",
                            "payload": {
                                **log_ctx,
                                "topic": topic,
                                "retry": 1,
                                "error_type": type(exc2).__name__,
                            },
                        }
                    },
                )
                raise
