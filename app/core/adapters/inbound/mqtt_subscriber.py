# ══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Adapters · Inbound(driving)   [폴더: adapters/inbound]
# 왜 이 레이어인가: 외부 입력(MQTT 브로커가 push하는 report 메시지)을 받아
#   토픽으로 발신자를 식별하고 JSON을 파싱한 뒤, type별로 주입된 콜백
#   (on_report/on_ack/on_hub_status)을 호출해 애플리케이션으로 "번역"만 한다.
#   저장·판정 같은 비즈니스 로직은 콜백 너머(application/domain)에 있다 →
#   바깥(MQTT)에서 안으로 들어오는 문이므로 inbound 어댑터.
# 의존 규칙: 바깥→안 한 방향. 어댑터는 ports·domain 계약과 common만 참조하고,
#   application 유스케이스는 콜백(Callable)로 주입받아 구체 구현을 직접 import하지 않는다.
# 경계 점검: ✅ import는 aiomqtt(인프라)·app.common(크로스커팅)·
#   app.core.ports.models.SensorReport(포트 계약)뿐. application/domain 구체
#   클래스나 fastapi를 직접 import하지 않고, 저장 로직은 container.py가 조립 단계에
#   꽂아주는 콜백(_callback/_ack_callback/_hub_status_callback)으로만 접근한다.
#   특히 _hub_status_callback 반환형을 object로 둬(line 56) 도메인 모델 Hub를
#   import하지 않고도 반환 있는 함수를 받는다 — 어댑터가 도메인을 모르게 지킨 흔적.
# ═══════════════════════════════════════════════════════
"""MQTT 인바운드 어댑터 — 허브(ESP32)가 발행한 report 메시지의 유일한 수신 창구.

데이터 흐름:
    허브 펌웨어 ──publish──> Mosquitto 브로커 ──push──> 이 subscriber
    (tempio/<hub_id>/report)                     (와일드카드 구독)

- 허브는 자기 MAC을 토픽에 박아 발행한다: `tempio/<hub_id>/report`
  (펌웨어 mqtt_handler.cpp — topicReport). 서버는 `tempio/+/report`
  와일드카드 하나로 모든 허브를 커버하므로, 허브가 늘어나도 구독 변경이 없다.
- pull이 아니라 push: 서버가 폴링하지 않는다. 브로커에 구독만 걸어두면
  메시지가 도착할 때마다 async for 루프가 깨어난다.
- 발신자 식별은 payload가 아니라 **토픽**으로 한다. 봉투 겉면(토픽)의
  가운데 세그먼트가 hub_id라서 JSON을 열기 전에 이미 누가 보냈는지 안다.

payload 라우팅 (전부 같은 토픽, JSON의 "type" 필드로 구분 — 펌웨어가 3종을
한 토픽에 실어 보낸다):
    type == "hub_status"  → 허브 자체 상태 스냅샷(5분 주기 heartbeat). Loki 로깅 후
                            hub_status_callback으로 위임 → 허브 last_seen_at 갱신.
    type == "cmd_ack"     → 명령 수행 결과. ack_callback으로 위임 (명령 상태 갱신).
    그 외 (node_id 있음)   → 센서 리포트. SensorReport로 파싱 후 report_callback으로
                            위임 → report_service → DB 저장 + last_seen_at 갱신.

헥사고날 경계: 이 어댑터는 "받아서 파싱해 콜백에 넘기기"까지만 한다.
저장·비즈니스 로직은 콜백 너머(application/domain 레이어)에 있고, 콜백 조립은
container.py(build_app_container)가 담당한다.
"""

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
    def __init__(self, broker_host: str = "localhost", broker_port: int = 1883) -> None:
        self.broker_host = broker_host
        self.broker_port = broker_port
        # 콜백 3개는 생성 시점엔 비어 있고 container.py가 조립 단계에서 꽂아준다.
        # (subscriber는 저장 로직을 몰라야 하므로 — ports & adapters)
        self._callback: Callable[[SensorReport], None] | None = None
        self._ack_callback: Callable[[str, int, bool], None] | None = None
        # 반환형 object = "반환값 무시" 의도. 실제 배선(container.py)은
        # device_registration.upsert_hub(str) -> Hub를 꽂는데, 어댑터가
        # 도메인 모델(Hub)을 import하지 않으면서 반환 있는 함수도 받도록
        # None 대신 object로 둔다 (Callable 반환형은 공변이라 Hub도 OK).
        self._hub_status_callback: Callable[[str], object] | None = None

    def on_report(self, callback: Callable[[SensorReport], None]) -> None:
        self._callback = callback

    def on_ack(self, callback: Callable[[str, int, bool], None]) -> None:
        self._ack_callback = callback

    def on_hub_status(self, callback: Callable[[str], object]) -> None:
        # hub_status(heartbeat) 수신 시 canonical hub_id 하나만 넘긴다 —
        # liveness 갱신에는 발신자 식별이면 충분하다 (payload 필드는 로깅으로 소비).
        self._hub_status_callback = callback

    async def run(self) -> None:
        # 바깥 while True = 재접속 루프. 브로커 연결이 살아있는 동안은 안쪽
        # async for에 머물고, MqttError로 끊기면 5초 쉬고 처음부터 다시 붙는다.
        while True:
            try:
                async with aiomqtt.Client(self.broker_host, self.broker_port) as client:
                    # "tempio/+/report" — '+'는 한 세그먼트 와일드카드.
                    # 모든 허브의 report를 이 구독 하나로 받는다.
                    await client.subscribe(MQTT_TOPIC_REPORT_PATTERN)
                    logger.info("mqtt connected, subscribed to %s", MQTT_TOPIC_REPORT_PATTERN)
                    # 메시지 대기 루프 — aiomqtt는 콜백(on_message) 방식이 아니라
                    # async iterator 방식. 메시지가 없으면 여기서 잠들어 있다가
                    # 브로커가 밀어주는 순간 한 바퀴 돈다.
                    async for message in client.messages:
                        await self._handle_message(message)
            # 브로커 연결 자체가 끊긴 경우 (네트워크 단절, 브로커 재시작 등).
            # 5초 백오프 후 while True 선두로 돌아가 재접속+재구독한다.
            # 주의: 이 클라이언트는 clean session이라 끊긴 동안 브로커에 도착한
            # QoS0 report는 유실된다 — report가 "최신값만 의미 있는" 데이터라
            # 의도적으로 감수하는 트레이드오프.
            except aiomqtt.MqttError as e:
                logger.warning(
                    "mqtt connection lost: %s, reconnecting in 5s...",
                    e,
                    extra={
                        "_obs": {
                            "event": "mqtt_connection_lost",
                            "log_group": "system",
                            "payload": {
                                "broker_host": self.broker_host,
                                "reconnect_delay_ms": 5000,
                            },
                        }
                    },
                )
                await asyncio.sleep(5)

    async def _handle_message(self, message) -> None:
        """report 토픽 메시지 1건 처리 — 파싱 후 type별로 콜백에 위임한다.

        run()의 async for에서 분리한 이유: MQTT 연결 없이 라우팅·위임 로직을
        단위 테스트하기 위해서다 (message는 .topic/.payload만 쓴다).
        """
        hub_id = None
        # 예외 로그의 실패 지점 라벨. 기본값 on_report = 분기 진입 전
        # (토픽/JSON 파싱) 실패는 최종적으로 report 경로로 간주 — 기존
        # 로그 스키마의 값 집합(on_report/on_ack/on_hub_status)을 유지한다.
        _callback_label = "on_report"
        try:
            # 발신자 식별: 토픽 "tempio/<hub_id>/report"의
            # 가운데 세그먼트가 곧 보낸 허브의 MAC이다.
            parts = str(message.topic).split("/")
            if len(parts) != 3:
                return
            # 펌웨어는 토픽에 콜론 없는 소문자 hub_id를 사용 (hub_id.cpp)
            # → canonical MAC으로 정규화
            hub_id = canonical_mac(parts[1])

            data: dict = json.loads(message.payload.decode())

            # ── 분기 1: 허브 상태 스냅샷 ──────────────────────
            # 펌웨어 hub_command.cpp handleHubStatus()가 발행.
            # 서버가 HUB_STATUS 명령을 내렸을 때 오는 요청-응답(pull)과,
            # 허브가 5분 주기로 자발 발행하는 heartbeat 두 경로가 있다.
            # 처리: Loki 로깅 + hub_status_callback 위임 → 허브 last_seen_at
            # 갱신 (upsert라 미등록 허브도 자동 등록되어 터지지 않는다).
            # 센서 리포트 경로(분기 3)와 별개로 허브 liveness를 추적한다 —
            # 노드가 하나도 안 붙은 허브도 heartbeat만으로 ONLINE 유지.
            if data.get("type") == "hub_status":
                _callback_label = "on_hub_status"
                # 구조화 로그(_obs.payload)에 실을 필드만 선별.
                # wifi_rssi는 heartbeat 펌웨어 작업(병렬 진행)에서 추가되는
                # 신규 필드 — 없으면 자연히 빠진다 (None 가드).
                # 전체 payload는 로그 메시지 문자열(%s)에는 남는다.
                _node_info: dict = {"hub_id": hub_id}
                for _field in (
                    "free_heap",
                    "uptime_ms",
                    "wifi_rssi",
                    "ble_connected",
                    "pending_slots",
                    "pending_commands",
                    "mqtt_connected",
                ):
                    if data.get(_field) is not None:
                        _node_info[_field] = data[_field]
                logger.info(
                    "hub_status from %s: %s",
                    hub_id,
                    data,
                    extra={
                        "_obs": {
                            "event": "hub_status_received",
                            "log_group": "telemetry",
                            "payload": _node_info,
                        }
                    },
                )
                # 콜백이 동기(blocking DB 작업)라 이벤트 루프를 막지
                # 않도록 to_thread로 감싼다 (cmd_ack와 동일 패턴).
                if self._hub_status_callback:
                    await asyncio.to_thread(self._hub_status_callback, hub_id)
                return

            # ── 분기 2: 명령 ACK ─────────────────────────────
            # 서버가 tempio/<hub_id>/commands로 내린 명령의 수행
            # 결과. ack_callback(container가 꽂아준 명령 상태 갱신
            # 로직)으로 위임한다. 콜백이 동기(blocking DB 작업)라
            # 이벤트 루프를 막지 않도록 to_thread로 감싼다.
            if data.get("type") == "cmd_ack":
                _callback_label = "on_ack"
                _cmd_id = data.get("cmd_id", 0)
                _success = bool(data.get("success", False))
                logger.info(
                    "mqtt ack from %s",
                    hub_id,
                    extra={
                        "_obs": {
                            "event": "mqtt_ack_received",
                            "log_group": "control",
                            "payload": {"hub_id": hub_id, "cmd_id": _cmd_id, "success": _success},
                        }
                    },
                )
                if self._ack_callback:
                    await asyncio.to_thread(
                        self._ack_callback,
                        hub_id,
                        _cmd_id,
                        _success,
                    )
                return

            # ── 분기 3 (기본): 센서 리포트 ────────────────────
            # type이 위 둘 다 아니면 센서노드가 BLE→허브 경유로
            # 올린 측정값으로 간주한다. report_callback →
            # report_service → upsert(hub/node) 경로로 DB 저장되며,
            # 이때 last_seen_at=now, status=ONLINE 갱신도 일어난다.
            # (허브 liveness는 분기 1의 heartbeat와 이 경로 양쪽에서
            # 갱신된다 — 노드 liveness는 이 경로만 담당.)
            #
            # 펌웨어는 payload의 node_id를 소문자+콜론으로 전송 (ble_data.cpp)
            # → canonical MAC으로 정규화 후 from_mqtt_payload 호출
            if "node_id" in data:
                data = {**data, "node_id": canonical_mac(data["node_id"])}
            report = SensorReport.from_mqtt_payload(hub_id, data)

            if self._callback:
                await asyncio.to_thread(self._callback, report)
        # 메시지 1건의 실패가 루프 전체를 죽이면 안 되므로 여기서
        # 전부 흡수한다. json 깨짐·미지의 type·필드 누락 등은
        # from_mqtt_payload 예외로 흘러들어와 ERROR 로그로 남는다.
        # (silent drop 아님 — Loki event=mqtt_message_error로 조회 가능)
        except Exception as e:
            logger.error(
                "mqtt parse error: %s",
                e,
                extra={
                    "_obs": {
                        "event": "mqtt_message_error",
                        "log_group": "system",
                        "payload": {
                            "topic": str(message.topic),
                            "hub_id": hub_id,
                            "callback": _callback_label,
                            "error_type": type(e).__name__,
                        },
                    }
                },
            )
