"""실펌웨어(hub_id.cpp/ble_data.cpp/cmd_ack_report.h) 충실 재현 — 모커.

실허브(ESP32) 없이 MQTT 파이프라인 E2E를 검증한다.

실펌웨어 MQTT 계약 (검증된 C++ 코드 기준):
  hub_id   : MAC 콜론 제거+소문자  "aabbccddeeff"  (hub_id.cpp)
  node_id  : BLE MAC 소문자+콜론   "aa:bb:cc:dd:ee:ff"  (ble_data.cpp)
  node_type: "sensor" / "ir"  소문자  (ble_data.cpp)
  cmd_ack  : {"type":"cmd_ack","node_id":"<ir mac>","cmd_id":N,"success":true(bool)}
  hub_status 키셋: {"type":"hub_status","ble_connected":N,"pending_slots":N,
                   "pending_commands":N,"free_heap":N,"uptime_ms":N,"mqtt_connected":true}

발행: tempio/{hub_id}/report   ← 센서 리포트(주기) + cmd_ack + hub_status
구독: tempio/{hub_id}/commands ← 서버 명령(IR_SEND 등) 수신 → 1초 뒤 ACK

서버 쪽 처리(실코드 기준):
  - report 수신 → 허브/노드 자동등록(upsert) + runtime.sensor_reports 저장
    - 서버가 canonical_mac으로 정규화하므로 소문자 MAC도 seed와 같은 레코드로 upsert됨
  - cmd_ack 수신 → runtime.command_logs + public.device_commands ACK 갱신

사용:
  PYTHONPATH=. uv run python scripts/mock_hub.py                 # seed 허브 MAC으로 시작
  PYTHONPATH=. uv run python scripts/mock_hub.py --interval 10   # 10초 간격 리포트
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import math
import time

import aiomqtt

logging.basicConfig(level=logging.INFO, format="%(asctime)s [mock-hub] %(message)s")
logger = logging.getLogger(__name__)

# seed(seed-live.sh)와 동일한 물리 MAC — 서버가 canonical_mac으로 정규화하므로 매칭됨
DEFAULT_HUB_MAC = "AA:BB:CC:DD:EE:01"
# 실펌웨어 형식: BLE MAC 소문자+콜론 (ble_data.cpp)
SENSOR_NODE_MAC = "aa:bb:cc:dd:ee:11"
IR_NODE_MAC = "aa:bb:cc:dd:ee:12"
ACK_DELAY_SEC = 1.0


def _firmware_hub_id(mac: str) -> str:
    """MAC 'AA:BB:CC:DD:EE:01' → 펌웨어 토픽 형식 'aabbccddee01' (hub_id.cpp)."""
    return mac.replace(":", "").lower()


def _sensor_report(started_at: float) -> dict:
    """실펌웨어 형식 센서 리포트. 사인파 기반 그럴듯한 값.

    node_type은 'sensor' 소문자 (ble_data.cpp).
    """
    minute = time.time() / 60.0
    return {
        "node_id": SENSOR_NODE_MAC,       # 소문자+콜론 (ble_data.cpp)
        "node_type": "sensor",             # 소문자 (ble_data.cpp) — 서버가 SENSOR_NODE로 정규화
        "temperature": round(25.0 + math.sin(minute / 7.0) * 1.5, 1),
        "humidity": round(48.0 + math.cos(minute / 5.0) * 4.0, 1),
        "lux": round(300.0 + math.cos(minute / 3.0) * 25.0, 1),
        "battery_voltage": 3.71,
        "ble_rssi": -58,
        "wifi_rssi": -47,
        "free_heap": 168_000,
        "uptime_ms": int((time.time() - started_at) * 1000),
    }


def _ir_health_report(started_at: float) -> dict:
    """IR 노드 헬스 리포트. node_type은 'ir' 소문자 (ble_data.cpp)."""
    return {
        "node_id": IR_NODE_MAC,            # 소문자+콜론 (ble_data.cpp)
        "node_type": "ir",                 # 소문자 (ble_data.cpp) — 서버가 IR_NODE로 정규화
        "battery_voltage": 3.68,
        "ble_rssi": -61,
        "wifi_rssi": -47,
        "free_heap": 152_000,
        "uptime_ms": int((time.time() - started_at) * 1000),
    }


async def _report_loop(client: aiomqtt.Client, topic: str, interval: float, started_at: float) -> None:
    while True:
        for report in (_sensor_report(started_at), _ir_health_report(started_at)):
            await client.publish(topic, json.dumps(report))
        logger.info(
            "report 발행 — temp=%s hum=%s",
            _sensor_report(started_at)["temperature"],
            _sensor_report(started_at)["humidity"],
        )
        await asyncio.sleep(interval)


async def _ack(client: aiomqtt.Client, topic: str, cmd_id: int) -> None:
    """cmd_ack 발행 — 실펌웨어 형식 (cmd_ack_report.h).

    success는 bool true (정수 1 아님).
    node_id는 IR 노드 MAC (소문자+콜론).
    """
    await asyncio.sleep(ACK_DELAY_SEC)
    ack_payload = {
        "type": "cmd_ack",
        "node_id": IR_NODE_MAC,            # IR 노드가 명령을 실행 (ble_data.cpp)
        "cmd_id": cmd_id,
        "success": True,                   # bool (cmd_ack_report.h — 정수 아님)
    }
    await client.publish(topic, json.dumps(ack_payload))
    logger.info("ACK 발행 — cmd_id=%s node_id=%s", cmd_id, IR_NODE_MAC)


async def _command_loop(client: aiomqtt.Client, report_topic: str, started_at: float) -> None:
    async for message in client.messages:
        try:
            data = json.loads(message.payload.decode())
        except json.JSONDecodeError:
            logger.warning("잘못된 명령 payload: %r", message.payload)
            continue
        for cmd in data.get("commands", []):
            cmd_type = cmd.get("type")
            cmd_id = cmd.get("cmd_id", 0)
            target = cmd.get("target")
            logger.info("명령 수신 — type=%s target=%s payload=%s", cmd_type, target, cmd.get("payload"))
            if cmd_type == "IR_SEND":
                logger.info("  (가상 에어컨에 IR 발사: %s)", cmd.get("payload"))
            if cmd_type == "HUB_STATUS":
                # hub_status 응답 — 실펌웨어 키셋 (hub_id.cpp/cmd_ack_report.h)
                await client.publish(
                    report_topic,
                    json.dumps(
                        {
                            "type": "hub_status",
                            "ble_connected": 2,           # 연결된 BLE 노드 수
                            "pending_slots": 5,
                            "pending_commands": 0,
                            "free_heap": 168_000,
                            "uptime_ms": int((time.time() - started_at) * 1000),
                            "mqtt_connected": True,
                        }
                    ),
                )
                continue
            asyncio.create_task(_ack(client, report_topic, cmd_id))


async def main() -> None:
    parser = argparse.ArgumentParser(description="tempio 펌웨어 모커")
    parser.add_argument("--hub-mac", default=DEFAULT_HUB_MAC)
    parser.add_argument("--broker-host", default="localhost")
    parser.add_argument("--broker-port", type=int, default=1883)
    parser.add_argument("--interval", type=float, default=30.0, help="리포트 주기(초)")
    args = parser.parse_args()

    # 실펌웨어 토픽: hub_id는 콜론 제거+소문자 (hub_id.cpp)
    hub_id = _firmware_hub_id(args.hub_mac)
    report_topic = f"tempio/{hub_id}/report"
    command_topic = f"tempio/{hub_id}/commands"
    started_at = time.time()

    while True:
        try:
            async with aiomqtt.Client(args.broker_host, args.broker_port) as client:
                await client.subscribe(command_topic)
                logger.info(
                    "기동 — hub_mac=%s hub_id(fw)=%s report→%s commands←%s interval=%ss",
                    args.hub_mac, hub_id, report_topic, command_topic, args.interval,
                )
                await asyncio.gather(
                    _report_loop(client, report_topic, args.interval, started_at),
                    _command_loop(client, report_topic, started_at),
                )
        except aiomqtt.MqttError as e:
            logger.warning("브로커 연결 끊김(%s) — 5초 후 재접속", e)
            await asyncio.sleep(5)


if __name__ == "__main__":
    asyncio.run(main())
