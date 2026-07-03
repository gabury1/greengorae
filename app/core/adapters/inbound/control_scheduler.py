import asyncio
import logging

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
            logger.info("🔄 control tick 시작")
            await self.usecase.run_all_stores()
            logger.info("✅ tick 완료 (%ss 후 다음)", self.interval_seconds)
            await asyncio.sleep(self.interval_seconds)
