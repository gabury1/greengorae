"""가짜 허브 — 화이트리스트 Replace 를 받으면 즉시 `applied_saved` 로 응답한다.

`scripts/mock_hub.py`(센서·IR 리포트 시뮬레이터)와는 목적이 다르다 — 이 스크립트는
**보고 경로 한 줄**만 검증하는 1회성 E2E 확인 도구다.
`tempio/{hub_id}/commands` 를 구독하다가 `{"whitelist": {...}}` 를 받으면, 그 자리에서
`tempio/{hub_id}/report` 로 `hub_status` + `whitelist`(phase=`applied_saved`, 받은 주소·
revision 그대로)를 되쏜다 — 실허브가 BLE 적용을 마친 뒤 상태를 보고하는 것을 흉내낸다.

사용법:
    uv run python scripts/hub_whitelist_fake_ack.py --hub-mac AA:BB:CC:DD:EE:01 \
        --broker-host localhost --broker-port 1883

옵션 없이 실행하면 첫 whitelist 메시지 하나를 받아 응답하고 종료한다(`--once`, 기본값) —
로컬 1회성 E2E 확인 용도라 계속 떠 있을 이유가 없다. `--forever` 를 주면 계속 받는다.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from datetime import datetime, timezone

import aiomqtt

sys.path.insert(0, ".")  # 레포 루트에서 실행한다는 전제 — MacAddress 재사용
from app.core.domain.models.device.values.mac_address import MacAddress  # noqa: E402

logging.basicConfig(level=logging.INFO, format="[fake-hub] %(message)s")
logger = logging.getLogger("fake_hub_whitelist_ack")


async def run(*, hub_mac: str, broker_host: str, broker_port: int, once: bool) -> None:
    topic_id = MacAddress(value=hub_mac).compact
    commands_topic = f"tempio/{topic_id}/commands"
    report_topic = f"tempio/{topic_id}/report"

    async with aiomqtt.Client(broker_host, broker_port) as client:
        await client.subscribe(commands_topic)
        logger.info("구독 시작: %s (허브 MAC=%s)", commands_topic, hub_mac)

        async for message in client.messages:
            try:
                data = json.loads(message.payload.decode())
            except Exception as exc:  # noqa: BLE001 - 진단 로그만 남기고 계속 듣는다
                logger.warning("payload 파싱 실패: %s", exc)
                continue

            whitelist = data.get("whitelist")
            if not isinstance(whitelist, dict):
                logger.info("whitelist 없는 메시지 — 무시: %s", data)
                continue

            addresses = whitelist.get("addresses", [])
            revision = whitelist.get("revision")
            request_id = whitelist.get("request_id")
            logger.info(
                "whitelist Replace 수신 — addresses=%s revision=%s request_id=%s",
                addresses,
                revision,
                request_id,
            )

            report_payload = json.dumps(
                {
                    "type": "hub_status",
                    "free_heap": 123456,
                    "uptime_ms": 60000,
                    "whitelist": {
                        "phase": "applied_saved",
                        "request_id": request_id,
                        "request_revision": revision,
                        "applied_revision": revision,
                        "applied_addresses": addresses,
                        "stored_revision": revision,
                        "stored_addresses": addresses,
                        "stored_state": "valid",
                        "controller_synced": True,
                        "capacity": 12,
                        "error_stage": "none",
                        "error_code": 0,
                    },
                },
                separators=(",", ":"),
            )
            await client.publish(report_topic, payload=report_payload, qos=1)
            logger.info(
                "hub_status(+whitelist applied_saved) 발행 완료 → %s @ %s",
                report_topic,
                datetime.now(timezone.utc).isoformat(),
            )

            if once:
                logger.info("--once 모드 — 응답 하나 보내고 종료한다.")
                return


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hub-mac", required=True, help="가짜 허브의 canonical MAC (예: AA:BB:CC:DD:EE:01)")
    parser.add_argument("--broker-host", default="localhost")
    parser.add_argument("--broker-port", type=int, default=1883)
    parser.add_argument("--forever", action="store_true", help="계속 듣는다(기본은 1회 응답 후 종료)")
    args = parser.parse_args()

    asyncio.run(
        run(
            hub_mac=args.hub_mac,
            broker_host=args.broker_host,
            broker_port=args.broker_port,
            once=not args.forever,
        )
    )


if __name__ == "__main__":
    main()
