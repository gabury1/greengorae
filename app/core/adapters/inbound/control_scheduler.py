import asyncio
import logging

from app.core.application.control.auto_control_usecase import AutoControlUsecase
from app.core.application.dashboard.list_stores_usecase import ListStoresUsecase

logger = logging.getLogger(__name__)


class ControlScheduler:
    """자동제어 오케스트레이션(전매장 순회·주기·매장별 예외격리)을 담는 inbound driving adapter.

    시간(타이머)을 외부 트리거로 받아 매장별 run_cycle을 구동한다. MqttSubscriber가
    MQTT 메시지를 받아 구동하는 것과 같은 결의 inbound adapter. 기존 main.py:_control_loop에
    박혀있던 책임을 진입점에서 분리한 것.
    """
    def __init__(self, list_stores_usecase: ListStoresUsecase,
                 auto_control_usecase: AutoControlUsecase,
                 interval_seconds: int, ambient_fallback: float):
        self.list_stores_usecase = list_stores_usecase
        self.auto_control_usecase = auto_control_usecase
        self.interval_seconds = interval_seconds
        self.ambient_fallback = ambient_fallback

    async def run_once(self) -> None:
        # 외측: 매장목록 조회 + 순회 전체를 감싼다(기존 _control_loop 외측 try와 동일 범위).
        #       목록조회 실패든 순회 중 예기치 못한 에러든 삼키고 다음 주기로 — 데몬은 안 죽는다.
        try:
            summaries = self.list_stores_usecase.execute()
            for summary in summaries:
                # 내측: 매장 1개 처리(상점 id 변환 포함). 한 매장이 터져도 다음 매장 계속.
                try:
                    store_id = str(summary.id)
                    result = await self.auto_control_usecase.run_cycle(
                        store_id=store_id, ambient_temperature=self.ambient_fallback)
                    logger.info("control cycle store=%s -> %s", store_id, result.status)
                except Exception:
                    logger.exception("control cycle 실패 store=%s", summary.id)
        except Exception:
            logger.exception("control loop 반복 실패")

    async def run(self) -> None:
        while True:
            await self.run_once()
            await asyncio.sleep(self.interval_seconds)
