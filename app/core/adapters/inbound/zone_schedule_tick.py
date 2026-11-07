"""adapters/inbound · 시간 트리거 — 벽시계 경계마다 존 시간표 발사를 한 번 깨운다."""

import asyncio
import logging
from datetime import UTC, datetime

from app.common.tracing import span
from app.core.application.control.dispatch_zone_schedule_usecase import (
    DispatchZoneScheduleUsecase,
)

logger = logging.getLogger(__name__)


class ZoneScheduleTick:
    def __init__(self, usecase: DispatchZoneScheduleUsecase, interval_seconds: int):
        self.usecase = usecase
        self.interval_seconds = interval_seconds

    async def run(self) -> None:
        """경계마다 한 번씩 깨어나 발사를 시킨다. 취소될 때까지 안 멈춘다.

        한 번이 터져도 루프는 산다 — 틱이 죽으면 그 매장의 시간표가 통째로 멈추는데,
        그 사실이 다음 경계까지 아무 데도 안 나타난다. `asyncio.CancelledError` 는
        `Exception` 이 아니라 여기 안 걸리고, lifespan 의 취소가 그대로 관통한다.
        """
        logger.info(
            "존 시간표 틱 시작",
            extra={
                "_obs": {
                    "event": "zone_schedule_tick_started",
                    "log_group": "system",
                    "payload": {"interval_seconds": self.interval_seconds},
                }
            },
        )
        while True:
            await asyncio.sleep(self._seconds_until_next_boundary(datetime.now(UTC)))
            try:
                await self._tick()
            except Exception:
                logger.exception("존 시간표 틱이 실패했다 — 다음 경계에 다시 돈다")

    async def _tick(self) -> None:
        """한 번 돌린다 — 결과를 세어 로그에 싣는다.

        `run` 의 루프에서 갈라 둔 이유는 `MqttSubscriber._handle_message` 와 같다:
        타이머 없이 위임만 단위 테스트하기 위해서다.
        """
        with span("zone_schedule_tick", count_queries=True):
            result = await self.usecase.execute()
            logger.info(
                "존 시간표 틱 완료",
                extra={
                    "_obs": {
                        "event": "zone_schedule_tick_complete",
                        "log_group": "control",
                        "payload": {
                            "tick_at": result.tick_at.isoformat(),
                            "zones_examined": result.zones_examined,
                            "zones_dispatched": result.zones_dispatched,
                            "zones_skipped_manual": result.zones_skipped_manual,
                            "stores_skipped_closed": result.stores_skipped_closed,
                            "rule_no_reading": result.rule_no_reading,
                            "commands_recorded": result.commands_recorded,
                            "commands_requeued": result.commands_requeued,
                            "commands_skipped_existing": result.commands_skipped_existing,
                            "commands_record_failed": result.commands_record_failed,
                            "aircons_unreachable": result.aircons_unreachable,
                        },
                    }
                },
            )

    def _seconds_until_next_boundary(self, now: datetime) -> float:
        """다음 경계까지 남은 초 — **경계 정각이면 0 이 아니라 한 주기**다.

        0 을 내면 같은 경계에서 곧바로 다시 깨어나 한 경계를 두 번 돌게 되고, 시계가 그 초에
        머무는 동안 루프가 쉬지 않는다. 나머지가 0 일 때 `주기 - 0` 이 이미 한 주기라
        갈래를 따로 두지 않는다 — 옛 판본에는 `if remainder else` 갈래가 있었는데 두 갈래가
        같은 값을 내는 죽은 조건이었다(2026-08-26 뮤테이션에서 드러났다).
        """
        return self.interval_seconds - now.timestamp() % self.interval_seconds
