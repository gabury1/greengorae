"""펌웨어 모커 — 실허브(ESP32) 없이 MQTT 파이프라인 E2E를 검증한다.

실허브와 동일한 프로토콜로 동작한다:
  발행: tempio/{hub_mac}/report   ← 센서 리포트(주기) + cmd_ack
  구독: tempio/{hub_mac}/commands ← 서버 명령(IR_SEND 등) 수신 → 1초 뒤 ACK

서버 쪽 처리(실코드 기준):
  - report 수신 → 허브/노드 자동등록(upsert) + runtime.sensor_reports 저장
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

DEFAULT_HUB_MAC = "AA:BB:CC:DD:EE:01"
SENSOR_NODE_MAC = "AA:BB:CC:DD:EE:11"
IR_NODE_MAC = "AA:BB:CC:DD:EE:12"
ACK_DELAY_SEC = 1.0


def _sensor_report(started_at: float) -> dict:
    """사인파 기반 그럴듯한 센서값. epoch 분 시드라 재시작해도 연속적이다."""
    minute = time.time() / 60.0
    return {
        "node_id": SENSOR_NODE_MAC,
        "node_type": "SENSOR_NODE",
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
    """IR 노드는 측정값 없이 헬스만 보고한다."""
    return {
        "node_id": IR_NODE_MAC,
        "node_type": "IR_NODE",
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
    await asyncio.sleep(ACK_DELAY_SEC)
    await client.publish(topic, json.dumps({"type": "cmd_ack", "cmd_id": cmd_id, "success": 1}))
    logger.info("ACK 발행 — cmd_id=%s", cmd_id)


async def _command_loop(client: aiomqtt.Client, hub_mac: str, report_topic: str, started_at: float) -> None:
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
                logger.info("  🔵 (가상 에어컨에 IR 발사: %s)", cmd.get("payload"))
            if cmd_type == "HUB_STATUS":
                await client.publish(
                    report_topic,
                    json.dumps(
                        {
                            "type": "hub_status",
                            "uptime_ms": int((time.time() - started_at) * 1000),
                            "free_heap": 168_000,
                            "nodes": [SENSOR_NODE_MAC, IR_NODE_MAC],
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

    report_topic = f"tempio/{args.hub_mac}/report"
    command_topic = f"tempio/{args.hub_mac}/commands"
    started_at = time.time()

    while True:
        try:
            async with aiomqtt.Client(args.broker_host, args.broker_port) as client:
                await client.subscribe(command_topic)
                logger.info("기동 — hub=%s report→%s commands←%s interval=%ss",
                            args.hub_mac, report_topic, command_topic, args.interval)
                await asyncio.gather(
                    _report_loop(client, report_topic, args.interval, started_at),
                    _command_loop(client, args.hub_mac, report_topic, started_at),
                )
        except aiomqtt.MqttError as e:
            logger.warning("브로커 연결 끊김(%s) — 5초 후 재접속", e)
            await asyncio.sleep(5)


if __name__ == "__main__":
    asyncio.run(main())
