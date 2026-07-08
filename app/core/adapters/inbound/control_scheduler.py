import asyncio
import logging
import time
from datetime import datetime, timezone

from app.core.application.control.scheduled_auto_control_usecase import ScheduledAutoControlUsecase

logger = logging.getLogger(__name__)


class ControlScheduler:
    """시간 트리거 inbound adapter — 주기마다 자동제어 오케스트레이션 usecase를 구동한다.

    오케스트레이션(매장순회·격리)은 ScheduledAutoControlUsecase(application)가 갖고,
    이 adapter는 타이머(주기·sleep)만 소유한다. MqttSubscriber가 MQTT 트리거를 구동하는 것과
    같은 결의 driving adapter.
    """
    def __init__(self, usecase: ScheduledAutoControlUsecase, interval_seconds: int):
        self.usecase = usecase
        self.interval_seconds = interval_seconds

    async def run(self) -> None:
        logger.info("⏱️ control scheduler 시작 (interval=%ss)", self.interval_seconds)
        while True:
            tick_id = datetime.now(timezone.utc).isoformat()
            _tick_start = time.monotonic()
            logger.info(
                "🔄 control tick 시작",
                extra={"_obs": {
                    "event": "control_tick_start",
                    "log_group": "control",
                    "payload": {"tick_id": tick_id},
                }},
            )
            await self.usecase.run_all_stores()
            _tick_ms = round((time.monotonic() - _tick_start) * 1000, 3)
            logger.info(
                "✅ tick 완료 (%ss 후 다음)", self.interval_seconds,
                extra={"_obs": {
                    "event": "control_tick_complete",
                    "log_group": "control",
                    "payload": {"tick_id": tick_id, "duration_ms": _tick_ms},
                }},
            )
            await asyncio.sleep(self.interval_seconds)
