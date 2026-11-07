"""adapters/inbound · 시간 트리거 — 벽시계 1분 경계마다 와치독 점검을 한 통 넣는다."""

import asyncio
import logging
from datetime import UTC, datetime

from app.core.ports.contracts.watchdog_job import WatchdogJob
from app.core.ports.external.job_queue import JobQueue

logger = logging.getLogger(__name__)


class WatchdogTick:
    """앱 안 와치독 틱. 운영에서 EventBridge 가 하는 일(경계마다 점검 한 통)을 앱 프로세스 안에서 한다.

    점검하지 않는다. 점검은 작업 큐 뒤의 와치독 라우터가 한다. 앱에서는 그 큐가 같은 프로세스 안
    큐라 이 틱 안에서 끝까지 돈다. 존 시간표 틱(`ZoneScheduleTick`)과 같은 모양이다.
    """

    def __init__(self, job_queue: JobQueue, interval_seconds: int):
        self.job_queue = job_queue
        self.interval_seconds = interval_seconds

    def start(self, *, enabled: bool) -> asyncio.Task | None:
        """`enabled` 면 `run` 을 태스크로 띄운다. 꺼져 있으면 띄우지 않고 `None`.

        `enabled` 는 존 시간표 틱과 같은 배치 플래그(`embedded_tick_scheduler`)다 — 운영에서
        EventBridge 가 점검을 넣기 시작하면 끈다.
        """
        if not enabled:
            logger.info(
                "앱 안 와치독 틱을 띄우지 않는다 — 점검은 밖(EventBridge)에서 온다",
                extra={"_obs": {"event": "watchdog_tick_disabled", "log_group": "system", "payload": {}}},
            )
            return None
        return asyncio.create_task(self.run())

    async def run(self) -> None:
        """경계마다 한 번씩 깨어나 점검을 넣는다. 취소될 때까지 안 멈춘다.

        한 번이 터져도 루프는 산다. `asyncio.CancelledError` 는 `Exception` 이 아니라 여기 안 걸리고,
        lifespan 의 취소가 그대로 관통한다.
        """
        logger.info(
            "와치독 틱 시작",
            extra={
                "_obs": {
                    "event": "watchdog_tick_started",
                    "log_group": "system",
                    "payload": {"interval_seconds": self.interval_seconds},
                }
            },
        )
        while True:
            await asyncio.sleep(self.seconds_until_next_boundary(datetime.now(UTC)))
            try:
                await self.tick(datetime.now(UTC))
            except Exception:
                logger.exception("와치독 틱이 실패했다 — 다음 경계에 다시 돈다")

    async def tick(self, now: datetime) -> None:
        """한 번 돌린다 — 깨어난 시각(`now`)이 속한 경계를 든 점검 한 통을 넣는다.

        `run` 의 루프에서 갈라 둔 것은 타이머 없이 위임만 단위 테스트하기 위해서다.
        """
        at = self.boundary_of(now)
        await self.job_queue.enqueue(WatchdogJob(at=at))
        logger.info(
            "와치독 틱 — 점검을 넣었다",
            extra={
                "_obs": {
                    "event": "watchdog_check_enqueued",
                    "log_group": "control",
                    "payload": {"at": at.isoformat()},
                }
            },
        )

    def boundary_of(self, now: datetime) -> datetime:
        """`now` 가 속한 경계 — 에포크부터 주기 단위로 내린 UTC 시각."""
        return datetime.fromtimestamp(
            now.timestamp() // self.interval_seconds * self.interval_seconds, tz=UTC
        )

    def seconds_until_next_boundary(self, now: datetime) -> float:
        """다음 경계까지 남은 초. 경계 정각이면 0 이 아니라 한 주기다 — 0 이면 같은 경계를 두 번 돈다."""
        return self.interval_seconds - now.timestamp() % self.interval_seconds
