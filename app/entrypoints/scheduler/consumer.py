"""스케줄러 · 큐 consumer. 계산 시작 신호 큐를 먼저 비우고, 핸들러가 끝낸 메시지만 지운다.

HTTP 라우터처럼 밖에서 안으로 부르는 쪽이다. 큐를 다루는 일은 여기서 하고, 작업 종류별
처리는 `ScheduleJobRouter` 가 고른 usecase 가 한다.
"""

import asyncio
import logging
from typing import Awaitable, Callable

from app.core.ports.contracts.queue_message import QueueMessage
from app.core.ports.contracts.schedule_job import ScheduleJob
from app.core.ports.external.job_consumer import JobConsumer
from app.core.ports.external.message_queue import MessageQueue

logger = logging.getLogger(__name__)


class ScheduleJobConsumer(JobConsumer):
    def __init__(
        self,
        *,
        schedule_trigger: MessageQueue,
        schedule_bucket: MessageQueue,
        handle: Callable[[ScheduleJob], Awaitable[None]],
        receive_max: int,
        wait_seconds: int,
    ):
        self.handle = handle
        self.receive_max = receive_max
        # 꺼내 볼 순서. 신호 큐가 먼저이고, 기다리는 것은 둘 다 비었을 때 신호 큐에서만 한다.
        #   신호 · 대기 0     펼치기는 금방 끝나고, 펼쳐야 버킷 작업이 생긴다
        #   버킷 · 대기 0     신호 큐에서 기다리면 버킷 작업이 메시지마다 그만큼 늦어진다
        #   신호 · 대기 N     쉬는 동안 신호가 오면 바로 깨어난다. 버킷 작업은 길어야 N 초 늦는다
        self.polls: tuple[tuple[MessageQueue, int], ...] = (
            (schedule_trigger, 0),
            (schedule_bucket, 0),
            (schedule_trigger, wait_seconds),
        )

    async def run_once(self) -> None:
        """한 바퀴를 돈다. `polls` 순서대로 꺼내 보고, 처음으로 메시지가 나온 큐 하나만 처리한다.

        메시지마다 본문을 읽어 핸들러에 넘기고, 핸들러가 끝낸 메시지만 지운다. 본문을 못 읽은
        메시지와 핸들러가 실패한 메시지는 지우지 않는다. 가시성 시간이 끝나면 다시 보이고, 받은
        횟수가 한도를 넘으면 큐가 DLQ 로 옮긴다.
        """
        for queue, wait_seconds in self.polls:
            # 큐 포트가 동기라 스레드에서 부른다. long poll 로 기다리는 동안 이벤트 루프를 막지 않는다.
            messages = await asyncio.to_thread(queue.dequeue, self.receive_max, wait_seconds)
            if messages:
                done = [message.handle for message in messages if await self._handle_one(message)]
                if done:
                    await asyncio.to_thread(queue.complete, done)
                return

    async def _handle_one(self, message: QueueMessage) -> bool:
        """메시지 하나를 읽어 핸들러에 넘긴다. 핸들러가 끝냈으면 참을 돌려주고, 그 메시지만 지운다."""
        try:
            job = ScheduleJob.from_json(message.body)
        except ValueError as exc:
            # 본문을 못 읽는 것은 넣는 쪽의 버그다. 지우면 원인을 볼 메시지가 사라지므로, 제어 워커와
            # 같이 남겨서 DLQ 로 보낸다.
            logger.error(
                "schedule job envelope unreadable: %s",
                exc,
                extra={
                    "_obs": {
                        "event": "schedule_job_invalid",
                        "log_group": "control",
                        "payload": {
                            "received_count": message.received_count,
                            "error_type": type(exc).__name__,
                        },
                    }
                },
            )
            return False
        try:
            await self.handle(job)
        except Exception as exc:
            logger.error(
                "schedule job failed: %s",
                exc,
                extra={
                    "_obs": {
                        "event": "schedule_job_failed",
                        "log_group": "control",
                        "payload": {
                            "kind": job.kind,
                            "tick_at": job.tick_at.isoformat(),
                            "received_count": message.received_count,
                            "error_type": type(exc).__name__,
                        },
                    }
                },
            )
            return False
        return True
