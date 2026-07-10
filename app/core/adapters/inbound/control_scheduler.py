import asyncio
import logging
import time
from datetime import datetime, timezone

from app.core.application.control.scheduled_auto_control_usecase import ScheduledAutoControlUsecase

logger = logging.getLogger(__name__)


def seconds_until_next_boundary(now: datetime, interval_seconds: int) -> float:
    """다음 interval 경계(:00/:05/:10…)까지 남은 초. 경계 정각이면 다음 경계까지 전체 interval.

    마감 정각 OFF·오픈 예열 시각의 지터를 줄이기 위해 tick을 벽시계 경계에 정렬한다(스펙 §2 틱).
    """
    epoch_seconds = now.timestamp()
    remainder = epoch_seconds % interval_seconds
    return interval_seconds - remainder if remainder else float(interval_seconds)


class ControlScheduler:
    """시간 트리거 inbound adapter — 주기마다 자동제어 오케스트레이션 usecase를 구동한다.

    오케스트레이션(매장순회·격리)은 ScheduledAutoControlUsecase(application)가 갖고,
    이 adapter는 타이머(주기·sleep)만 소유한다. MqttSubscriber가 MQTT 트리거를 구동하는 것과
    같은 결의 driving adapter. tick은 interval 경계(5분 정렬)에 맞춘다.
    """
    def __init__(self, usecase: ScheduledAutoControlUsecase, interval_seconds: int):
        self.usecase = usecase
        self.interval_seconds = interval_seconds

    async def run(self) -> None:
        logger.info("⏱️ control scheduler 시작 (interval=%ss, 경계 정렬)", self.interval_seconds)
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
            sleep_seconds = seconds_until_next_boundary(
                datetime.now(timezone.utc), self.interval_seconds
            )
            logger.info(
                "✅ tick 완료 (%.0fs 후 다음 경계)", sleep_seconds,
                extra={"_obs": {
                    "event": "control_tick_complete",
                    "log_group": "control",
                    "payload": {"tick_id": tick_id, "duration_ms": _tick_ms},
                }},
            )
            await asyncio.sleep(sleep_seconds)
