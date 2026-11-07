"""와치독 · 큐 consumer. 와치독 큐 하나를 꺼내 핸들러에 넘기고, 핸들러가 끝낸 메시지만 지운다.

HTTP 라우터처럼 밖에서 안으로 부르는 쪽이다. 큐를 다루는 일은 여기서 하고, 점검은
`WatchdogJobRouter` 가 고른 usecase 가 한다.
"""

import asyncio
import logging
from typing import Awaitable, Callable

from app.core.ports.contracts.queue_message import QueueMessage
from app.core.ports.contracts.watchdog_job import WatchdogJob
from app.core.ports.external.job_consumer import JobConsumer
from app.core.ports.external.message_queue import MessageQueue

logger = logging.getLogger(__name__)


class WatchdogJobConsumer(JobConsumer):
    def __init__(
        self,
        *,
        watchdog_check: MessageQueue,
        handle: Callable[[WatchdogJob], Awaitable[None]],
        receive_max: int,
        wait_seconds: int,
    ):
        self.watchdog_check = watchdog_check
        self.handle = handle
        self.receive_max = receive_max
        # 큐가 하나라 늘 기다리며 꺼낸다. 점검은 1분마다 한 통이라 쉬는 동안 기다려도 늦어지는 일이 없다.
        self.wait_seconds = wait_seconds

    async def run_once(self) -> None:
        """한 바퀴를 돈다. 와치독 큐에서 꺼내 메시지마다 핸들러에 넘기고, 핸들러가 끝낸 메시지만 지운다.

        본문을 못 읽은 메시지와 핸들러가 실패한 메시지는 지우지 않는다. 가시성 시간이 끝나면 다시
        보이고, 받은 횟수가 한도를 넘으면 큐가 DLQ 로 옮긴다.
        """
        # 큐 포트가 동기라 스레드에서 부른다. long poll 로 기다리는 동안 이벤트 루프를 막지 않는다.
        messages = await asyncio.to_thread(self.watchdog_check.dequeue, self.receive_max, self.wait_seconds)
        done = [message.handle for message in messages if await self.handle_one(message)]
        if done:
            await asyncio.to_thread(self.watchdog_check.complete, done)

    async def handle_one(self, message: QueueMessage) -> bool:
        """메시지 하나를 읽어 핸들러에 넘긴다. 핸들러가 끝냈으면 참을 돌려주고, 그 메시지만 지운다."""
        try:
            job = WatchdogJob.from_json(message.body)
        except ValueError as exc:
            # 본문을 못 읽는 것은 넣는 쪽의 버그다. 지우면 원인을 볼 메시지가 사라지므로, 다른 워커와
            # 같이 남겨서 DLQ 로 보낸다.
            logger.error(
                "watchdog job envelope unreadable: %s",
                exc,
                extra={
                    "_obs": {
                        "event": "watchdog_job_invalid",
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
                "watchdog job failed: %s",
                exc,
                extra={
                    "_obs": {
                        "event": "watchdog_job_failed",
                        "log_group": "control",
                        "payload": {
                            "at": job.at.isoformat(),
                            "received_count": message.received_count,
                            "error_type": type(exc).__name__,
                        },
                    }
                },
            )
            return False
        return True
