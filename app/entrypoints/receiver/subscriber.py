"""`PahoReportSubscriber` — 브로커에서 보고를 받아 `ReportItem` 으로 넘기고, 시키는 mid 만 PUBACK 한다."""

import logging
from collections.abc import Callable
from typing import Any

import paho.mqtt.client as mqtt

from app.common.clock import utc_now
from app.common.constants import MQTT_TOPIC_REPORT_PATTERN
from app.core.domain.models.device.values.mac_address import MacAddress
from app.core.ports.contracts.queue_message import ReportItem

logger = logging.getLogger(__name__)

_REPORT_QOS = 1
_KEEPALIVE_SECONDS = 60
_RECONNECT_MIN_SECONDS = 1
_RECONNECT_MAX_SECONDS = 30

# 토픽 검사는 구독 패턴을 갈라 쓴다 — `+` 자리가 허브 주소, 나머지는 글자 그대로 맞아야 한다.
_PATTERN_LEVELS = MQTT_TOPIC_REPORT_PATTERN.split("/")
_HUB_LEVEL = _PATTERN_LEVELS.index("+")


def _default_client_factory(client_id: str) -> mqtt.Client:
    return mqtt.Client(
        mqtt.CallbackAPIVersion.VERSION2,
        client_id=client_id,
        clean_session=False,
        protocol=mqtt.MQTTv311,
        manual_ack=True,
    )


def _hub_segment(topic: str) -> str | None:
    levels = topic.split("/")
    if len(levels) != len(_PATTERN_LEVELS):
        return None
    if any(want != "+" and want != got for want, got in zip(_PATTERN_LEVELS, levels, strict=True)):
        return None
    return levels[_HUB_LEVEL]


class PahoReportSubscriber:
    """영구 세션(`clean_session=False`) · 수동 ACK · 공유 구독(`$share/<group>/tempio/+/report`) 구독기.

    받은 것을 어디에 쌓고 언제 ACK 할지는 모른다 — `on_report` 로 넘기고 `ack` 로 시키는 대로 한다.
    ACK 전에 끊기면 브로커가 같은 메시지를 다시 주므로, 받은 것을 잃지 않는다. JSON 은 열지 않는다 —
    파싱은 저장 워커의 몫이다.

    스레드는 둘이다. paho 의 루프 스레드(`start` 가 띄운다)가 접속 · 재접속 · 콜백(`on_*`)을 맡고,
    메인 스레드가 `start` · `stop` · `ack` 를 부른다. `ack` 는 PUBACK 을 paho 의 보낼 줄에 넣고
    루프 스레드를 깨우기만 하므로 다른 스레드에서 불러도 된다(paho 2.1 `Client._packet_queue`).
    종료할 때 구독을 풀지 않는다 — 영구 세션의 구독이 남아야 꺼진 동안 온 보고를 브로커가 쌓아 둔다.

    Args:
        host: 브로커 주소.
        port: 브로커 포트.
        client_id: 영구 세션의 이름. 다시 붙을 때 같은 값이어야 미확인 메시지를 다시 받는다.
        share_group: 공유 구독 그룹. 같은 그룹의 구독기끼리 한 건을 하나만 받는다.
        on_report: 받은 보고와 그 mid 를 넘길 곳. `ValueError` 를 던지면 그 보고는 버리고 ACK 한다.
        client_factory: client id 로 paho 클라이언트를 만든다. 단위 테스트가 가짜를 끼운다.
    """

    def __init__(
        self,
        *,
        host: str,
        port: int,
        client_id: str,
        share_group: str,
        on_report: Callable[[ReportItem, int], None],
        client_factory: Callable[[str], Any] | None = None,
    ) -> None:
        self.host = host
        self.port = port
        self.client_id = client_id
        self.topic = f"$share/{share_group}/{MQTT_TOPIC_REPORT_PATTERN}"
        self.on_report = on_report
        self.stopping = False
        self.subscribed = False
        self.client = (client_factory or _default_client_factory)(client_id)
        self.client.on_connect = self.on_connect
        self.client.on_message = self.on_message
        self.client.on_subscribe = self.on_subscribe
        self.client.on_disconnect = self.on_disconnect

    # --- paho 콜백 (루프 스레드) ---

    def on_connect(self, client: Any, userdata: Any, flags: Any, reason_code: Any, properties: Any) -> None:
        if reason_code.is_failure:
            logger.warning("mqtt connect refused by %s:%d: %s", self.host, self.port, reason_code)
            return
        logger.info(
            "mqtt connected to %s:%d as %s, subscribing %s", self.host, self.port, self.client_id, self.topic
        )
        client.subscribe(self.topic, qos=_REPORT_QOS)

    def on_subscribe(self, client: Any, userdata: Any, mid: Any, reason_codes: Any, properties: Any) -> None:
        refused = [code for code in reason_codes if code.is_failure]
        if refused:
            self.subscribed = False
            logger.error("mqtt subscribe %s refused: %s", self.topic, refused)
            return
        self.subscribed = True
        logger.info("mqtt subscribed %s", self.topic)

    def on_disconnect(
        self, client: Any, userdata: Any, flags: Any, reason_code: Any, properties: Any
    ) -> None:
        self.subscribed = False
        logger.log(logging.INFO if self.stopping else logging.WARNING, "mqtt disconnected: %s", reason_code)

    def on_message(self, client: Any, userdata: Any, message: Any) -> None:
        """보고 한 건을 `ReportItem` 으로 만들어 `on_report` 에 넘긴다. 예외를 밖으로 내지 않는다.

        다시 받아도 또 못 쓸 것 — 패턴 밖 토픽 · 허브 주소가 아닌 토픽 · utf-8 이 아닌 본문 ·
        `on_report` 가 `ValueError` 로 거절한 항목 — 은 로그를 남기고 버리며 ACK 한다. ACK 하지 않으면
        그 메시지가 세션의 in-flight 한 칸을 영구히 차지한다. 그 밖의 예외는 로그만 남기고 ACK 하지
        않는다 — 끊었다 다시 붙을 때 브로커가 다시 준다. paho 는 `suppress_exceptions` 가 꺼져 있으면
        콜백 예외를 다시 던져 루프 스레드를 끝내므로(paho 2.1 `Client._handle_on_message`) 여기서 전부
        잡는다.
        """
        try:
            hub_segment = _hub_segment(message.topic)
            if hub_segment is None:
                self._drop(client, message, "topic outside the subscription pattern")
                return
            try:
                hub_mac = MacAddress(value=hub_segment).value
            except ValueError:
                self._drop(client, message, f"topic level {hub_segment!r} is not a hub mac")
                return
            try:
                raw = message.payload.decode("utf-8")
            except UnicodeDecodeError:
                self._drop(client, message, "payload is not utf-8")
                return
            try:
                self.on_report(ReportItem(hub_mac=hub_mac, received_at=utc_now(), raw=raw), message.mid)
            except ValueError as refused:
                self._drop(client, message, f"refused by the forwarder: {refused}")
        except Exception:
            logger.exception("report mid %s failed unexpectedly; left unacked for redelivery", message.mid)

    def _drop(self, client: Any, message: Any, reason: str) -> None:
        logger.warning("report on %s dropped and acked: %s", message.topic, reason)
        self.ack([message.mid])

    # --- 메인 스레드가 부르는 것 ---

    def start(self) -> None:
        """브로커에 붙기 시작하고 바로 돌아온다.

        첫 접속 실패와 끊긴 뒤 재접속은 paho 루프 스레드가 1 · 2 · 4 … 30초 백오프로 스스로 한다
        (paho 2.1 `Client._thread_main` 이 `loop_forever(retry_first_connection=True)` 를 돈다).
        `stop` 뒤에 다시 불러도 된다 — 같은 client id 로 붙으므로 미확인 메시지를 다시 받는다.
        """
        self.stopping = False
        self.client.reconnect_delay_set(min_delay=_RECONNECT_MIN_SECONDS, max_delay=_RECONNECT_MAX_SECONDS)
        self.client.connect_async(self.host, self.port, keepalive=_KEEPALIVE_SECONDS)
        self.client.loop_start()

    def stop(self) -> None:
        """DISCONNECT 를 보내고 루프 스레드가 끝날 때까지 기다린다. 구독은 풀지 않는다.

        돌아온 뒤에는 콜백이 더 불리지 않는다. 그 전에 `ack` 로 넣은 PUBACK 은 DISCONNECT 보다 먼저
        나간다(보낼 줄은 넣은 순서다).
        """
        self.stopping = True
        self.client.disconnect()
        self.client.loop_stop()

    def ack(self, mids: list[int]) -> None:
        """받은 순서대로 PUBACK 한다. 큐에 들어간 것만 넘겨야 한다 — 여기서는 가리지 않는다.

        mid 0 은 건너뛴다. QoS0 으로 온 메시지는 mid 가 0 이고 돌려줄 것이 없다(MQTT 패킷 id 는
        1~65535). PUBACK mid=0 을 보내면 브로커가 protocol error 로 연결을 끊는다 — mosquitto 2 실측.
        지금 펌웨어와 가상 허브는 보고를 QoS0 으로 보낸다(D13).

        Args:
            mids: `on_report` 로 받은 mid 들.
        """
        for mid in mids:
            if mid:
                self.client.ack(mid, _REPORT_QOS)

    def is_subscribed(self) -> bool:
        """마지막 SUBACK 이 성공이고 그 뒤로 끊기지 않았으면 True."""
        return self.subscribed
