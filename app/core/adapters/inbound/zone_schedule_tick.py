"""adapters/inbound · 시간 트리거 — 벽시계 경계마다 계산 시작 신호를 한 통 넣는다."""

import asyncio
import logging
from datetime import UTC, datetime

from app.common.tracing import span
from app.core.ports.contracts.schedule_job import ScheduleTriggerJob
from app.core.ports.external.job_queue import JobQueue

logger = logging.getLogger(__name__)


class ZoneScheduleTick:
    """앱 안 틱. 운영에서 EventBridge 가 하는 일(경계마다 신호 한 통)을 앱 프로세스 안에서 한다.

    계산하지 않는다. 신호를 받아 버킷으로 펼치고 버킷마다 계산하는 것은 작업 큐 뒤의 스케줄러
    라우터다. 앱에서는 그 큐가 같은 프로세스 안 큐라 이 틱 안에서 끝까지 돈다.
    """

    def __init__(
        self,
        job_queue: JobQueue,
        interval_seconds: int,
        *,
        buckets: int,
    ):
        self.job_queue = job_queue
        self.interval_seconds = interval_seconds
        self.buckets = buckets

    def start(self, *, enabled: bool) -> asyncio.Task | None:
        """`enabled` 면 `run` 을 태스크로 띄운다. 꺼져 있으면 띄우지 않고 `None`.

        `enabled` 는 배치 플래그(`embedded_tick_scheduler`)다 — 운영에서 EventBridge 가 신호를 넣기
        시작하면 끈다. 자동 끄기가 아니다.
        """
        if not enabled:
            logger.info(
                "앱 안 틱을 띄우지 않는다 — 계산 시작 신호는 밖(EventBridge)에서 온다",
                extra={
                    "_obs": {"event": "zone_schedule_tick_disabled", "log_group": "system", "payload": {}}
                },
            )
            return None
        return asyncio.create_task(self.run())

    async def run(self) -> None:
        """경계마다 한 번씩 깨어나 신호를 넣는다. 취소될 때까지 안 멈춘다.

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
                await self._tick(datetime.now(UTC))
            except Exception:
                logger.exception("존 시간표 틱이 실패했다 — 다음 경계에 다시 돈다")

    async def _tick(self, now: datetime) -> None:
        """한 번 돌린다 — 깨어난 시각(`now`)이 속한 경계를 든 신호 한 통을 넣는다.

        `run` 의 루프에서 갈라 둔 이유는 `MqttSubscriber._handle_message` 와 같다:
        타이머 없이 위임만 단위 테스트하기 위해서다. 버킷마다 한 일은 스케줄러 라우터가 로그로 남긴다.
        """
        tick_at = self._boundary_of(now)
        with span("zone_schedule_tick", count_queries=True):
            await self.job_queue.enqueue(ScheduleTriggerJob(tick_at=tick_at, buckets=self.buckets))
        logger.info(
            "존 시간표 틱 — 계산 시작 신호를 넣었다",
            extra={
                "_obs": {
                    "event": "zone_schedule_trigger_enqueued",
                    "log_group": "control",
                    "payload": {"tick_at": tick_at.isoformat(), "buckets": self.buckets},
                }
            },
        )

    def _boundary_of(self, now: datetime) -> datetime:
        """`now` 가 속한 경계 — 에포크부터 주기 단위로 내린 UTC 시각."""
        return datetime.fromtimestamp(
            now.timestamp() // self.interval_seconds * self.interval_seconds, tz=UTC
        )

    def _seconds_until_next_boundary(self, now: datetime) -> float:
        """다음 경계까지 남은 초 — **경계 정각이면 0 이 아니라 한 주기**다.

        0 을 내면 같은 경계에서 곧바로 다시 깨어나 한 경계를 두 번 돌게 되고, 시계가 그 초에
        머무는 동안 루프가 쉬지 않는다. 나머지가 0 일 때 `주기 - 0` 이 이미 한 주기라
        갈래를 따로 두지 않는다 — 옛 판본에는 `if remainder else` 갈래가 있었는데 두 갈래가
        같은 값을 내는 죽은 조건이었다(2026-08-26 뮤테이션에서 드러났다).
        """
        return self.interval_seconds - now.timestamp() % self.interval_seconds
