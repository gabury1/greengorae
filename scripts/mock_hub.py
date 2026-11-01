"""실펌웨어(hub_id.cpp/ble_data.cpp/cmd_ack_report.h) 충실 재현 — 모커.

실허브(ESP32) 없이 MQTT 파이프라인 E2E를 검증한다.

╔══════════════════════════════════════════════════════════════════════════╗
║  0. 이 파일이 뭔지 — 한 문단                                              ║
╠══════════════════════════════════════════════════════════════════════════╣
║  진짜 허브(ESP32 펌웨어)가 MQTT로 하는 행동을 그대로 흉내 내는 "가짜 허브".║
║  서버 입장에선 진짜 허브인지 모커인지 구분 못 한다(같은 토픽·같은 JSON).  ║
║  진짜 허브를 매장에 설치하지 않고도, 내 노트북에서 서버 전체 흐름        ║
║  (센서 수신 → DB 저장 → 제어 명령 발행 → ACK)을 돌려볼 수 있게 한다.      ║
╚══════════════════════════════════════════════════════════════════════════╝

──────────────────────────────────────────────────────────────────────────
1. 먼저 알아야 할 두 개념 (MQTT, asyncio) — 모르면 이 파일이 안 읽힌다
──────────────────────────────────────────────────────────────────────────
● MQTT (메시지 브로커 방식 통신)
  - 중간에 "브로커"(여기선 Mosquitto)라는 우체국이 있다.
  - 주고받는 단위는 "토픽"이라는 주소. 예: "tempio/aabbccddee01/report".
  - 발행(publish): 토픽에 메시지를 던진다.   (편지를 우체통에 넣기)
  - 구독(subscribe): 토픽을 듣겠다고 등록.   (그 주소로 오는 편지 받기)
  - 보내는 쪽과 받는 쪽은 서로를 직접 모른다. 브로커만 안다(느슨한 결합).
  - 이 모커:  report 토픽에 "발행"하고,  commands 토픽을 "구독"한다.
    서버:     report 토픽을 "구독"하고,  commands 토픽에 "발행"한다. (거울)

● asyncio (파이썬 비동기 — 단일 스레드 협업 멀티태스킹)
  - 이 모커는 두 가지 일을 동시에 해야 한다:
      (a) 주기적으로 센서 리포트 발행   (b) 서버 명령을 항상 듣다가 ACK
  - 스레드를 두 개 띄우는 대신, asyncio는 한 스레드에서 둘을 "번갈아" 돌린다.
  - 키워드 정리:
      async def      → 이 함수는 "코루틴"(중간에 멈췄다 재개 가능한 함수)
      await X        → X가 끝날 때까지 "여기서 양보"하고, 그 사이 다른 코루틴 실행
      asyncio.gather → 여러 코루틴을 동시에 켜고 같이 기다림 (report+command 루프)
      create_task    → 코루틴을 "백그라운드로 던지고" 나는 즉시 다음 일 (ACK 비동기 발사)
  - 즉 await가 박힌 지점마다 제어권이 이벤트 루프로 돌아가 다른 일이 끼어든다.

──────────────────────────────────────────────────────────────────────────
2. 내가 발행한 메시지가 서버에서 어떻게 처리되나 (조사로 확인한 실제 경로)
──────────────────────────────────────────────────────────────────────────
모든 수신 입구 = app/core/adapters/inbound/mqtt_subscriber.py (토픽 구독 + 4종 분기).
서버는 받자마자 MAC을 canonical_mac()으로 정규화(app/common/mac.py:16) →
모커가 소문자로 보내도 seed가 깔아둔 대문자 레코드와 같은 디바이스로 붙는다.

★ 2026-08-17부터 **리포트가 곧 등록이 아니다.** upsert 앞에 기기 대장(devices) 게이트가
  섰다 — 대장에 없는 MAC, 폐기된 MAC, 대장에 적힌 것과 다른 종류로 보고해 온 MAC은
  전부 거부되고 배치 줄(hubs/nodes)이 만들어지지 않는다. 즉 모커가 쓸 MAC은 먼저
  대장에 있어야 한다. seed가 깔아주거나(첫 쌍), --register가 올려준다(증설분).
  일부러 거부를 내보고 싶으면 --hub-mac에 아무 MAC이나 주거나 --type-mismatch를 쓴다.

 [① 센서 리포트]  node_type="sensor", temperature 있음
   mqtt_subscriber.py:39-75  (수신·파싱)
     → report_service.process_report()         (도메인 서비스, container.py:158서 콜백 등록)
         → 대장 게이트  → 없거나 폐기거나 종류 불일치면 여기서 끝 (배치 안 생김)
         → upsert_hub()   → hubs 테이블 (last_seen_at, status='ONLINE')
         → upsert_node()  → nodes 테이블 (node_type='SENSOR_NODE'로 정규화)
         → 구조화 로그(로키)                        (원시 수신 로그)
         → telemetry create()    → public.sensor_readings (대시보드·제어 알고리즘이 읽는 곳)
   ※ 제어 루프(decide)가 보는 온도는 public.sensor_readings에서 온다.

 [② IR 헬스 리포트]  node_type="ir", temperature 없음
   ①과 같은 경로지만 temperature가 없어 telemetry create() 건너뜀.
   → nodes 등록(node_type='IR_NODE') + 로그 한 줄만. (온도 우물 X)

 [③ cmd_ack]  type="cmd_ack", cmd_id, success
   mqtt_subscriber.py:56-64  ("type"=="cmd_ack" 분기 → 센서처리 스킵)
     → command_ack_service.process_ack()
         → telemetry settle()          → runtime.command_logs  (pending → success/fail)
         → update_device_command_ack() → public.device_commands (PENDING/SENT → ACKED/FAILED)
   ※ cmd_id로 매칭한다. 서버가 명령 보낼 때 채번해둔 그 번호를 그대로 되돌려야 함.

 [④ hub_status]  type="hub_status"
   mqtt_subscriber.py:52-54  → logger.info만 찍고 continue. DB 저장 없음(상태 점검용).

──────────────────────────────────────────────────────────────────────────
3. 반대로, 서버가 나(허브)에게 명령 보내는 경로 — 내가 _command_loop으로 받는 것
──────────────────────────────────────────────────────────────────────────
 트리거(둘 중 하나):
   - 자동제어 5분 루프  main.py:18-38 → auto_control_usecase.run_cycle()
   - 대시보드 수동제어  manual_control_usecase.py → send_command()
 공통 발행 경로:
   command_service.send_command()
     → cmd_id 채번(runtime.command_logs의 max+1) + command_logs INSERT(status='pending')
     → mqtt_publisher.publish_commands() → "tempio/{hub_id}/commands"에 발행
        payload = {"commands":[{"target","type":"IR_SEND","payload":{...},"cmd_id"}]}
 → 이게 아래 _command_loop으로 들어와 1초 뒤 ③ cmd_ack로 회신된다(루프 완성).

──────────────────────────────────────────────────────────────────────────
4. 실펌웨어 MQTT 계약 (검증된 C++ 코드 기준 — 글자 하나 틀리면 서버가 못 알아먹음)
──────────────────────────────────────────────────────────────────────────
  hub_id   : MAC 콜론 제거+소문자  "aabbccddeeff"  (hub_id.cpp)
  node_id  : BLE MAC 소문자+콜론   "aa:bb:cc:dd:ee:ff"  (ble_data.cpp)
  node_type: "sensor" / "ir"  소문자  (ble_data.cpp)  ← 서버가 SENSOR_NODE/IR_NODE로 승격
  cmd_ack  : {"type":"cmd_ack","node_id":"<ir mac>","cmd_id":N,"success":true(bool)}
  hub_status 키셋: {"type":"hub_status","ble_connected":N,"pending_slots":N,
                   "pending_commands":N,"free_heap":N,"uptime_ms":N,"mqtt_connected":true}

  발행: tempio/{hub_id}/report   ← 센서 리포트(주기) + cmd_ack + hub_status
  구독: tempio/{hub_id}/commands ← 서버 명령(IR_SEND 등) 수신 → 1초 뒤 ACK

──────────────────────────────────────────────────────────────────────────
5. 이 모커가 진짜 허브와 다르게 "단순화/생략"한 것 (착각 방지)
──────────────────────────────────────────────────────────────────────────
  - 온도가 IR 명령에 반응하지 않는다. 켜라는 명령을 받아도 온도는 그냥 랜덤.
    → "에어컨 켜면 내려간다"는 인과(W 식별)는 greengorae-sim의 몫. 여긴 배관 검증용.
  - 실제 BLE 통신·IR LED 발사 없음. 명령 받으면 로그만 찍고 무조건 success=true ACK.
  - 노드는 항상 정상(배터리·신호 고정값). 끊김·오류 시나리오 없음.

사용:
  PYTHONPATH=. uv run python scripts/mock_hub.py                 # seed 허브 MAC으로 시작
  PYTHONPATH=. uv run python scripts/mock_hub.py --interval 10   # 10초 간격 리포트
  PYTHONPATH=. uv run python scripts/mock_hub.py --sensors 2 --ir-nodes 2  # 노드 2개씩

  # 증설분은 seed에 없으므로 대장에 먼저 올린다 (안 하면 게이트가 전부 거부한다)
  PYTHONPATH=. uv run python scripts/mock_hub.py --sensors 5 --register

  # 게이트가 실제로 막는지 보는 셋
  ... --hub-mac 02:00:00:00:00:99          # 미등록 → DEVICE_NOT_REGISTERED
  ... --register --type-mismatch           # 센서로 등록한 MAC에 ir 리포트 → DEVICE_TYPE_MISMATCH
  (폐기 거부는 --register 뒤 POST /dashboard/devices/{mac}/retire 하고 다시 띄우면 본다)

  # 바깥 브로커에 실허브처럼 wss 로 붙는다 (개발 서버 — deploy/dev/README.md)
  ... --broker-url wss://mqtt-dev.greengorae.com/mqtt --hub-mac 02:00:00:00:01:01 \\
      --node-mac-prefix 02:00:00:00:01:
  (모커를 여럿 띄울 때는 --hub-mac 과 --node-mac-prefix 를 함께 바꾼다 — 앞자리를 안 바꾸면
   허브만 다르고 노드 MAC 은 전부 aa:bb:cc:dd:ee:11/12 로 겹친다)
"""

from __future__ import annotations

import argparse  # CLI 인자 파싱 (--interval, --sensors 등)
import asyncio  # 비동기 — report 루프와 command 루프를 한 스레드서 동시에 (위 §1 참고)
import json  # MQTT payload는 전부 JSON 문자열로 주고받음
import logging
import math  # 부수 필드(humidity/lux)를 사인파로 만들 때 사용
import random  # 센서 온도를 랜덤(20~30℃)으로 생성 — 인과 없음(모커라서, §5)
import re
import ssl  # wss 접속 때 인증서 검증용 기본 컨텍스트
import time  # uptime/주기 계산용 wall-clock
from urllib.parse import urlsplit

import aiomqtt  # 비동기 MQTT 클라이언트 (paho 기반)
import httpx  # --register 가 대장 등록 API를 부를 때만 쓴다 (MQTT 경로와 무관)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [mock-hub] %(message)s")
logger = logging.getLogger(__name__)

# ── 디바이스 식별자 상수 ──────────────────────────────────────────────────
# seed(seed-live.sh)와 동일한 물리 MAC. 서버가 canonical_mac()으로 정규화하므로
# 모커가 소문자로 보내도 seed가 깔아둔 허브 레코드(대문자)에 그대로 붙는다.
DEFAULT_HUB_MAC = "AA:BB:CC:DD:EE:01"
# 실펌웨어 형식: BLE MAC 소문자+콜론 (ble_data.cpp)
# 노드 MAC은 베이스 'aa:bb:cc:dd:ee:' 뒤 16진 오프셋으로 생성 (_node_macs 참조)
NODE_MAC_BASE = "aa:bb:cc:dd:ee:"
# 첫 센서=...:11, 첫 IR=...:12 (seed-live.sh가 등록해둔 노드 MAC과 일치 — 고정).
# 이 둘을 시작점 삼아 노드를 2씩 띄워 증설한다(아래 _node_macs).
SENSOR_MAC_START = 0x11
IR_MAC_START = 0x12
ACK_DELAY_SEC = 1.0  # 명령 수신 후 ACK까지 지연 — 실허브의 IR 발사 왕복을 흉내


def _firmware_hub_id(mac: str) -> str:
    """MAC 'AA:BB:CC:DD:EE:01' → 펌웨어 토픽 형식 'aabbccddee01' (hub_id.cpp).

    MQTT 토픽은 콜론 없는 소문자 hex만 쓴다. 서버도 topic_hub_id()로 똑같이
    토픽을 만들어 구독하므로(app/common/mac.py:29), 여기서 형식을 안 맞추면
    내가 발행한 메시지가 서버 토픽과 안 겹쳐 영영 안 닿는다.
    """
    return mac.replace(":", "").lower()


def _node_macs(start: int, count: int, prefix: str = NODE_MAC_BASE) -> list[str]:
    """노드 MAC 리스트 생성 — start부터 2씩 증가(센서=홀수, IR=짝수로 비충돌).

    예: start=0x11(센서) → 11, 13, 15…  /  start=0x12(IR) → 12, 14, 16…

    왜 2씩 띄우나? 센서 시작(0x11)과 IR 시작(0x12)이 딱 1 차이라,
    각자 +2씩 가면 센서는 홀수(11,13,15) IR은 짝수(12,14,16)로 갈라져
    두 부류의 MAC이 절대 겹치지 않는다(같은 노드로 오인 방지).
    """
    # f"...{값:02x}" = 정수를 2자리 16진 문자열로 (예: 0x11 → "11", 0x1a → "1a")
    return [f"{prefix}{start + 2 * i:02x}" for i in range(count)]


_MAC_PREFIX_RE = re.compile(r"^(?:[0-9a-f]{2}:){4}[0-9a-f]{2}:?$")


def _node_mac_prefix(value: str) -> str:
    """`--node-mac-prefix` 검증 — 다섯 옥텟(`aa:bb:cc:dd:ee:`)만 받고 소문자·끝콜론으로 맞춘다.

    노드 MAC 은 이 앞자리 뒤에 오프셋 한 옥텟을 붙여 만든다(`_node_macs`). 다섯 옥텟이
    아니면 MAC 이 여섯 옥텟이 안 되어 서버가 거부하므로 시작부터 막는다.
    """
    lowered = value.strip().lower()
    if not _MAC_PREFIX_RE.match(lowered):
        raise argparse.ArgumentTypeError(
            f"노드 MAC 앞자리는 다섯 옥텟이어야 한다 (예 aa:bb:cc:dd:ee:) — {value!r}"
        )
    return lowered if lowered.endswith(":") else f"{lowered}:"


# 스킴 → (전송, TLS, 기본 포트). 펌웨어는 wss://mqtt.greengorae.com/mqtt 로 붙는다.
_BROKER_SCHEMES: dict[str, tuple[str, bool, int]] = {
    "mqtt": ("tcp", False, 1883),
    "tcp": ("tcp", False, 1883),
    "ws": ("websockets", False, 80),
    "wss": ("websockets", True, 443),
}
DEFAULT_WEBSOCKET_PATH = "/mqtt"  # 펌웨어 MQTT_BROKER_URI 의 경로와 같다


def _broker_url(value: str) -> str:
    """`--broker-url` 검증 — 아는 스킴과 호스트가 있어야 한다."""
    parts = urlsplit(value)
    if parts.scheme not in _BROKER_SCHEMES or not parts.hostname:
        raise argparse.ArgumentTypeError(
            f"브로커 URL 은 mqtt:// · ws:// · wss:// 중 하나에 호스트가 있어야 한다 — {value!r}"
        )
    return value


def _broker_client_kwargs(args: argparse.Namespace) -> dict:
    """인자 → `aiomqtt.Client(**kwargs)`.

    `--broker-url` 이 있으면 그것이 이긴다. 없으면 예전처럼 `--broker-host`·`--broker-port`
    로 평문 TCP 에 붙는다(기존 사용법 그대로). wss 는 기본 TLS 컨텍스트로 인증서를 검증한다.
    """
    if not args.broker_url:
        return {"hostname": args.broker_host, "port": args.broker_port}
    parts = urlsplit(args.broker_url)
    transport, tls, default_port = _BROKER_SCHEMES[parts.scheme]
    kwargs: dict = {"hostname": parts.hostname, "port": parts.port or default_port}
    if transport == "websockets":
        kwargs["transport"] = "websockets"
        kwargs["websocket_path"] = parts.path or DEFAULT_WEBSOCKET_PATH
    if tls:
        kwargs["tls_context"] = ssl.create_default_context()
    return kwargs


def _sensor_report(node_id: str, started_at: float) -> dict:
    """센서 리포트 한 건(dict) 생성. 온도는 랜덤(20~30℃), 부수 필드는 사인파.

    서버 행로(§2-①): 이 dict가 JSON으로 report 토픽에 실리면
      mqtt_subscriber → report_service.process_report
      → nodes 등록(SENSOR_NODE) + public.sensor_readings.
    decide(제어 알고리즘)가 읽는 온도는 결국 여기서 출발한 public.sensor_readings 값.

    node_id 인자로 어느 센서가 보낸 리포트인지 구분 — 센서가 여러 개면
    호출자가 각 MAC을 넣어 노드별 리포트를 만든다.
    """
    minute = time.time() / 60.0  # humidity/lux 사인파의 위상 — 분 단위로 천천히 출렁
    return {
        "node_id": node_id,  # 소문자+콜론 (ble_data.cpp) → 서버가 canonical_mac 정규화
        "node_type": "sensor",  # 소문자 (ble_data.cpp) — 서버가 'SENSOR_NODE'로 승격
        # 핵심: 온도는 인과 없는 순수 랜덤. "에어컨 켜면 ↓" 모델 없음(모커라서, §5).
        "temperature": round(random.uniform(20.0, 30.0), 1),
        "humidity": round(48.0 + math.cos(minute / 5.0) * 4.0, 1),  # 48±4 천천히 출렁
        "lux": round(300.0 + math.cos(minute / 3.0) * 25.0, 1),  # 300±25 조도
        "battery_voltage": 3.71,  # 고정 — 모커는 배터리 방전 시나리오 없음
        "ble_rssi": -58,
        "wifi_rssi": -47,
        "free_heap": 168_000,
        "uptime_ms": int((time.time() - started_at) * 1000),  # 기동 후 경과(ms)
    }


def _ir_health_report(node_id: str, started_at: float) -> dict:
    """IR 노드 헬스 리포트 한 건. node_type은 'ir' 소문자 (ble_data.cpp).

    IR 노드는 온도를 안 잰다 — 자기 배터리/신호/heap 같은 '생존 신고'만 보낸다.
    서버 행로(§2-②): temperature가 없어 public.sensor_readings는 건너뛰고
    nodes 등록(IR_NODE) + 로그 한 줄만 남는다.
    이 등록이 있어야 서버가 "이 허브에 IR 노드가 붙어있다"고 알고 명령을 보낼 수 있다.
    """
    return {
        "node_id": node_id,  # 소문자+콜론 (ble_data.cpp)
        "node_type": "ir",  # 소문자 (ble_data.cpp) — 서버가 'IR_NODE'로 승격
        "battery_voltage": 3.68,
        "ble_rssi": -61,
        "wifi_rssi": -47,
        "free_heap": 152_000,
        "uptime_ms": int((time.time() - started_at) * 1000),
    }


async def _report_loop(
    client: aiomqtt.Client,
    topic: str,
    interval: float,
    started_at: float,
    sensor_macs: list[str],  # 발행할 센서 MAC 목록 (개수 = --sensors)
    ir_macs: list[str],  # 발행할 IR MAC 목록   (개수 = --ir-nodes)
) -> None:
    """주기 리포트 루프 — interval초마다 모든 노드 리포트를 report 토픽에 발행.

    진짜 허브가 BLE 노드들을 폴링해 주기적으로 서버에 보고하는 행동을 흉내.
    이 루프와 _command_loop이 main()의 gather로 동시에 돈다(§1 asyncio).
    """
    while True:  # 종료 없음 — 프로세스가 살아있는 한 계속 보고
        # 이번 주기에 보낼 리포트들을 한 번에 만든다(노드 개수만큼 dict 리스트)
        sensor_reports = [_sensor_report(mac, started_at) for mac in sensor_macs]
        ir_reports = [_ir_health_report(mac, started_at) for mac in ir_macs]
        # 센서 + IR 리포트를 차례로 발행. 각 리포트 = 독립 MQTT 메시지(서버가 한 건씩 처리).
        for report in (*sensor_reports, *ir_reports):
            await client.publish(topic, json.dumps(report))  # dict → JSON 문자열 → 발행
        logger.info(
            "report 발행 — sensors=%d ir=%d temps=%s",
            len(sensor_reports),
            len(ir_reports),
            [r["temperature"] for r in sensor_reports],  # 이번에 보낸 온도들 로깅
        )
        await asyncio.sleep(interval)  # 다음 주기까지 양보 → 그 사이 _command_loop이 돈다


async def _ack(client: aiomqtt.Client, topic: str, cmd_id: int, node_id: str) -> None:
    """cmd_ack 한 건 발행 — 실펌웨어 형식 (cmd_ack_report.h).

    의미: 명령을 받은 IR 노드가 "그 명령 잘 실행했다"고 회신.
    서버 행로(§2-③): command_ack_service.process_ack → command_logs/device_commands를
    pending → success로 갱신. cmd_id로 어느 명령에 대한 응답인지 매칭한다.

    주의: success는 bool true (정수 1 아님). node_id는 명령 target IR 노드 MAC.
    """
    await asyncio.sleep(ACK_DELAY_SEC)  # 실허브의 IR 발사 왕복 시간(1초)을 흉내내며 양보
    ack_payload = {
        "type": "cmd_ack",
        "node_id": node_id,  # 명령 받은 그 IR 노드 (아래 _command_loop서 target 에코)
        "cmd_id": cmd_id,  # 서버가 보낸 cmd_id를 그대로 되돌려 매칭시킴
        "success": True,  # bool (cmd_ack_report.h — 모커는 항상 성공, §5)
    }
    await client.publish(topic, json.dumps(ack_payload))
    logger.info("ACK 발행 — cmd_id=%s node_id=%s", cmd_id, node_id)


async def _command_loop(
    client: aiomqtt.Client, report_topic: str, started_at: float, default_ir_mac: str
) -> None:
    """명령 수신 루프 — 서버가 commands 토픽에 보낸 명령을 받아 처리.

    서버가 §3 경로로 발행한 명령이 여기로 들어온다.
    default_ir_mac: 명령에 target이 없을 때 ACK에 쓸 fallback IR MAC.
    """
    # 구독한 commands 토픽으로 메시지가 올 때마다 한 건씩 깨어난다(무한 비동기 이터레이터).
    # 메시지가 없으면 await에서 잠들어 있고, 그 사이 _report_loop이 돈다.
    async for message in client.messages:
        try:
            data = json.loads(message.payload.decode())  # bytes → JSON dict
        except json.JSONDecodeError:
            logger.warning("잘못된 명령 payload: %r", message.payload)
            continue  # 깨진 메시지는 버리고 다음 메시지 대기
        # 서버는 명령을 {"commands": [ {...}, {...} ]} 배열로 묶어 보낸다(§3 payload 형식).
        for cmd in data.get("commands", []):
            cmd_type = cmd.get("type")  # "IR_SEND" / "HUB_STATUS" 등
            cmd_id = cmd.get("cmd_id", 0)  # ACK에 되돌릴 식별자
            target = cmd.get("target")  # 명령 대상 IR 노드 MAC
            logger.info("명령 수신 — type=%s target=%s payload=%s", cmd_type, target, cmd.get("payload"))
            if cmd_type == "IR_SEND":
                # 진짜라면 여기서 IR LED로 에어컨에 신호를 쏜다. 모커는 로그만(§5).
                # payload = {"power":"ON","mode":"COOL","temp":26} 또는 {"power":"OFF"}.
                # 모커는 이 payload를 온도 모델에 반영하지 않는다(의도된 단순화 — 온도는 랜덤).
                logger.info("  (가상 에어컨에 IR 발사: %s)", cmd.get("payload"))
            if cmd_type == "HUB_STATUS":
                # 서버가 허브 상태를 물으면 hub_status 한 건 회신 — 실펌웨어 키셋
                # (hub_id.cpp/cmd_ack_report.h). 서버는 이걸 받아도 로그만 찍는다(§2-④).
                # ACK 대상이 아니므로 곧장 응답하고 continue로 아래 ACK를 건너뛴다.
                await client.publish(
                    report_topic,
                    json.dumps(
                        {
                            "type": "hub_status",
                            "ble_connected": 2,  # 연결된 BLE 노드 수
                            "pending_slots": 5,
                            "pending_commands": 0,
                            "free_heap": 168_000,
                            "uptime_ms": int((time.time() - started_at) * 1000),
                            "mqtt_connected": True,
                        }
                    ),
                )
                continue  # hub_status는 ACK 대상 아님 → 아래 ACK 스킵
            # IR_SEND(및 기타 명령)는 1초 뒤 ACK. target 없으면 첫 IR MAC fallback.
            # create_task = ACK 코루틴을 백그라운드로 던지고 '즉시' 다음 명령 처리로 넘어감
            # (ACK의 1초 sleep 동안 다른 명령 수신이 막히지 않도록 — §1 create_task).
            asyncio.create_task(_ack(client, report_topic, cmd_id, target or default_ir_mac))


async def _register_devices(
    api_base: str,
    api_token: str | None,
    entries: list[tuple[str, str]],
) -> None:
    """이 모커가 쓸 MAC들을 기기 대장에 올린다 (`POST /dashboard/devices`).

    왜 필요한가: 서버가 리포트를 받기 전에 대장을 본다. seed가 깔아주는 것은 첫 쌍뿐이라
    `--sensors 3` 같은 증설분은 대장에 없어 전부 거부된다 — 노드가 안 생기고 리포트가
    조용히 버려진다.

    왜 SQL이 아니라 API인가: 이 창구를 실제로 밟아 보는 것 자체가 스모크다(`seed-live.sh`가
    허브 배정·페어링을 API로 도는 것과 같은 근거). DB에 직접 INSERT하면 값객체·중복 판정을
    통째로 건너뛴다.

    인증: 로컬은 `TEMPIO_ENABLE_DEV_DASHBOARD_AUTH=true`(+`TEMPIO_ENVIRONMENT=local`)면
    토큰 없이 통과한다. 그 우회를 안 켠 서버에 쏠 때만 `--api-token`이 필요하다.

    Args:
        api_base: 서버 origin. 예 `http://localhost:8000`.
        api_token: Bearer 토큰. dev 우회가 켜져 있으면 None 이어도 된다.
        entries: `(MAC, device_type)` 쌍. device_type 은 대장 어휘(대문자)다.
    """
    headers = {"Authorization": f"Bearer {api_token}"} if api_token else {}
    async with httpx.AsyncClient(base_url=api_base, timeout=10.0, headers=headers) as client:
        for mac, device_type in entries:
            res = await client.post(
                "/api/v1/dashboard/devices",
                json={"mac_address": mac, "device_type": device_type, "note": "mock_hub"},
            )
            if res.status_code == 409:
                # 이미 대장에 있다 — seed가 깔아둔 첫 쌍이거나 이전 실행분이다. 멱등하게 넘긴다.
                logger.info("대장 등록 생략(이미 있음) — %s", mac)
            elif res.is_success:
                logger.info("대장 등록 — %s (%s)", mac, device_type)
            else:
                # 나머지는 삼키지 않는다. 삼키면 MQTT가 돌기 시작한 뒤 "노드가 왜 안 생기지"로
                # 나타나고, 그때는 원인이 여기라는 게 안 보인다.
                raise RuntimeError(f"대장 등록 실패 {mac} — HTTP {res.status_code} {res.text}")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="tempio 펌웨어 모커")
    parser.add_argument("--hub-mac", default=DEFAULT_HUB_MAC)
    parser.add_argument("--broker-host", default="localhost", help="평문 TCP 브로커 호스트")
    parser.add_argument("--broker-port", type=int, default=1883, help="평문 TCP 브로커 포트")
    parser.add_argument(
        "--broker-url",
        type=_broker_url,
        default=None,
        help="mqtt://host[:port] · ws://host[:port]/path · wss://host[:port]/path. "
        "주면 --broker-host/--broker-port 보다 우선한다. 경로를 빼면 /mqtt. "
        "예 wss://mqtt-dev.greengorae.com/mqtt",
    )
    parser.add_argument(
        "--node-mac-prefix",
        type=_node_mac_prefix,
        default=NODE_MAC_BASE,
        help=f"노드 MAC 앞 다섯 옥텟 (기본 {NODE_MAC_BASE}). 모커를 여럿 띄울 때 겹치지 않게 바꾼다",
    )
    parser.add_argument("--interval", type=float, default=30.0, help="리포트 주기(초)")
    parser.add_argument("--sensors", type=int, default=1, help="센서 노드 개수")
    parser.add_argument("--ir-nodes", type=int, default=1, help="IR 노드 개수")
    parser.add_argument(
        "--register",
        action="store_true",
        help="MQTT 시작 전에 쓸 MAC들을 기기 대장에 올린다 (증설분은 seed에 없어 필수)",
    )
    parser.add_argument("--api-base", default="http://localhost:8000", help="--register 가 부를 서버 origin")
    parser.add_argument(
        "--api-token", default=None, help="--register 용 Bearer 토큰 (dev 우회 켜져 있으면 불필요)"
    )
    parser.add_argument(
        "--type-mismatch",
        action="store_true",
        help="센서로 등록된 MAC으로 ir 리포트를 쏜다 — 게이트의 DEVICE_TYPE_MISMATCH 확인용",
    )
    return parser


async def main() -> None:
    """진입점 — 인자 파싱 → (대장 등록) → 토픽 구성 → 브로커 접속 → 두 루프 동시 실행."""
    args = _build_parser().parse_args()

    # 실펌웨어 토픽 형식으로 hub_id 변환(콜론 제거+소문자). 이걸로 두 토픽을 만든다.
    hub_id = _firmware_hub_id(args.hub_mac)
    report_topic = f"tempio/{hub_id}/report"  # 내가 발행하는 토픽 (서버가 구독)
    command_topic = f"tempio/{hub_id}/commands"  # 내가 구독하는 토픽 (서버가 발행)
    started_at = time.time()  # uptime 계산 기준점

    # 인자 개수만큼 노드 MAC 목록 생성. 첫 쌍(11/12)은 seed와 매칭되어 기존 E2E가
    # 안 깨진다. 추가분은 13/14, 15/16…으로 비충돌 증설(서버가 자동등록할 새 노드).
    sensor_macs = _node_macs(SENSOR_MAC_START, args.sensors, args.node_mac_prefix)
    ir_macs = _node_macs(IR_MAC_START, args.ir_nodes, args.node_mac_prefix)

    # 등록은 **참 종류로** 한다. --type-mismatch 와 함께 써야 "대장엔 센서, 보고는 ir" 이라는
    # 어긋남이 만들어진다 — 등록까지 어긋나게 하면 게이트가 아니라 대장이 틀린 것이 된다.
    if args.register:
        await _register_devices(
            args.api_base,
            args.api_token,
            [
                (args.hub_mac, "HUB"),
                *((mac, "SENSOR_NODE") for mac in sensor_macs),
                *((mac, "IR_NODE") for mac in ir_macs),
            ],
        )

    if args.type_mismatch:
        # 센서 MAC을 IR 리포트 쪽으로 옮긴다. 서버가 'ir' 을 IR_NODE 로 승격해 대장의
        # SENSOR_NODE 와 부딪히고, 그 거절이 DEVICE_TYPE_MISMATCH 다.
        logger.warning("--type-mismatch — 센서 MAC %s 로 ir 리포트를 쏜다(게이트가 막아야 정상)", sensor_macs)
        ir_macs = sensor_macs
        sensor_macs = []

    # IR이 0개여도 ACK fallback MAC은 있어야 하므로 안전망(첫 IR MAC으로).
    default_ir_mac = ir_macs[0] if ir_macs else f"{args.node_mac_prefix}{IR_MAC_START:02x}"

    broker_kwargs = _broker_client_kwargs(args)

    while True:  # 연결이 끊겨도(브로커 다운 등) 재접속하며 영구 동작
        try:
            # async with: 이 블록을 벗어나면 클라이언트를 자동 정리(연결 종료)
            async with aiomqtt.Client(**broker_kwargs) as client:
                await client.subscribe(command_topic)  # 명령 토픽 구독 시작
                logger.info(
                    "기동 — broker=%s hub_mac=%s hub_id(fw)=%s report→%s commands←%s interval=%ss sensors=%s ir=%s",
                    args.broker_url or f"mqtt://{args.broker_host}:{args.broker_port}",
                    args.hub_mac,
                    hub_id,
                    report_topic,
                    command_topic,
                    args.interval,
                    sensor_macs,
                    ir_macs,
                )
                # 두 루프를 동시에 굴린다(§1). 하나가 예외로 멈추면 gather가 깨지며
                # 바깥 except로 떨어져 재접속한다.
                await asyncio.gather(
                    _report_loop(client, report_topic, args.interval, started_at, sensor_macs, ir_macs),
                    _command_loop(client, report_topic, started_at, default_ir_mac),
                )
        except aiomqtt.MqttError as e:
            # 브로커 다운/네트워크 끊김 → 5초 쉬고 while 처음으로 돌아가 재접속
            logger.warning("브로커 연결 끊김(%s) — 5초 후 재접속", e)
            await asyncio.sleep(5)


if __name__ == "__main__":
    # asyncio.run = 이벤트 루프를 만들어 main() 코루틴을 끝까지 돌린다(프로그램 시작점)
    asyncio.run(main())
