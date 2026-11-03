"""제어 워커 · 큐 consumer. 수동 명령 큐를 먼저 비우고, 핸들러가 끝낸 메시지만 지운다.

HTTP 라우터처럼 밖에서 안으로 부르는 쪽이다. 큐를 다루는 일은 여기서 하고, 작업 종류별
처리는 `ControlJobRouter` 가 고른 usecase 가 한다.
"""

import asyncio
import logging
from typing import Awaitable, Callable

from app.core.ports.contracts.control_job import ControlJob
from app.core.ports.contracts.queue_message import QueueMessage
from app.core.ports.external.job_consumer import JobConsumer
from app.core.ports.external.message_queue import MessageQueue

logger = logging.getLogger(__name__)


class ControlJobConsumer(JobConsumer):
    def __init__(
        self,
        *,
        manual_command: MessageQueue,
        auto_command: MessageQueue,
        handle: Callable[[ControlJob], Awaitable[None]],
        receive_max: int,
        wait_seconds: int,
    ):
        self.handle = handle
        self.receive_max = receive_max
        # 꺼내 볼 순서. 수동 명령 큐가 먼저이고, 기다리는 것은 둘 다 비었을 때 수동 명령 큐에서만 한다.
        #   수동 · 대기 0     메시지가 있으면 자동 명령 큐보다 먼저 처리한다
        #   자동 · 대기 0     수동 명령 큐에서 기다리면 자동 명령 큐의 묶음이 메시지마다 그만큼 늦어진다
        #   수동 · 대기 N     쉬는 동안 수동 명령이 오면 바로 깨어난다. 자동 묶음은 길어야 N 초 늦는다
        self.polls: tuple[tuple[MessageQueue, int], ...] = (
            (manual_command, 0),
            (auto_command, 0),
            (manual_command, wait_seconds),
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
            job = ControlJob.from_json(message.body)
        except ValueError as exc:
            # 본문을 못 읽는 것은 넣는 쪽의 버그다. 지우면 원인을 볼 메시지가 사라지므로, 저장 워커와
            # 같이 남겨서 DLQ 로 보낸다.
            logger.error(
                "control job envelope unreadable: %s",
                exc,
                extra={
                    "_obs": {
                        "event": "control_job_invalid",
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
                "control job failed: %s",
                exc,
                extra={
                    "_obs": {
                        "event": "control_job_failed",
                        "log_group": "control",
                        "payload": {
                            "kind": job.kind,
                            "received_count": message.received_count,
                            "error_type": type(exc).__name__,
                        },
                    }
                },
            )
            return False
        return True
