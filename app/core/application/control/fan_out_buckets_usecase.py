"""application · Usecase — 계산 시작 신호 하나를 버킷 작업 여럿으로 펼쳐 버킷 큐에 넣는다. 스케줄러가 부른다."""

import logging
from datetime import datetime, timedelta
from typing import Callable

from app.common.clock import utc_now
from app.core.ports.contracts.schedule_job import ScheduleBucketJob, ScheduleTriggerJob
from app.core.ports.external.job_queue import JobQueue

logger = logging.getLogger(__name__)


class FanOutBucketsUsecase:
    """신호 하나를 버킷 작업 `buckets` 개(`k = 0 … buckets-1`)로 펼친다. 매장을 고르는 일은 버킷 계산이 한다."""

    def __init__(
        self,
        bucket_queue: JobQueue,
        max_age: timedelta,
        clock: Callable[[], datetime] = utc_now,
    ):
        self.bucket_queue = bucket_queue
        self.max_age = max_age
        self.clock = clock

    async def execute(self, job: ScheduleTriggerJob) -> None:
        """신호를 버킷 작업으로 펼쳐 넣는다.

        1. `max_age`(한 주기)보다 오래된 신호는 펼치지 않고 버린다. 그 사이 다음 신호가 이미 왔다
        2. `k` 마다 버킷 작업 하나를 넣는다. `tick_at` · `buckets` 는 신호가 들고 온 값 그대로다

        Raises:
            큐에 넣지 못하면 그대로 올린다. consumer 가 신호를 지우지 않아 다시 오면 처음부터 다시
            펼친다. 두 번 들어간 버킷은 버킷 계산이 명령 하나로 거른다.
        """
        # 1
        age = self.clock() - job.tick_at
        if age > self.max_age:
            logger.warning(
                "schedule trigger stale: tick_at=%s age=%s",
                job.tick_at.isoformat(),
                age,
                extra={
                    "_obs": {
                        "event": "schedule_trigger_stale",
                        "log_group": "control",
                        "payload": {"tick_at": job.tick_at.isoformat(), "age_seconds": age.total_seconds()},
                    }
                },
            )
            return

        # 2
        for k in range(job.buckets):
            await self.bucket_queue.enqueue(ScheduleBucketJob(tick_at=job.tick_at, buckets=job.buckets, k=k))
