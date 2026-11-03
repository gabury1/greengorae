"""SQS 로 `JobQueue` 를 구현하는 어댑터. 작업의 `queue_name` 을 보고 넣을 큐를 고른다."""

import asyncio
from typing import Optional

from app.core.ports.contracts.queue_job import QueueJob, QueueName
from app.core.ports.external.job_queue import JobQueue
from app.core.ports.external.message_queue import MessageQueue


class SqsJobQueue(JobQueue):
    """`queue_name` 마다 `MessageQueue` 하나를 필드로 쥔다. 조립하는 쪽은 쓸 큐만 주고 나머지는 비워 둔다."""

    def __init__(
        self,
        *,
        manual_command: Optional[MessageQueue] = None,
        auto_command: Optional[MessageQueue] = None,
        schedule_trigger: Optional[MessageQueue] = None,
        schedule_bucket: Optional[MessageQueue] = None,
        watchdog_check: Optional[MessageQueue] = None,
    ):
        self.queues: dict[QueueName, Optional[MessageQueue]] = {
            QueueName.MANUAL_COMMAND: manual_command,
            QueueName.AUTO_COMMAND: auto_command,
            QueueName.SCHEDULE_TRIGGER: schedule_trigger,
            QueueName.SCHEDULE_BUCKET: schedule_bucket,
            QueueName.WATCHDOG_CHECK: watchdog_check,
        }

    async def enqueue(self, job: QueueJob) -> None:
        """작업 한 건을 그 `queue_name` 의 큐에 넣는다. 큐 포트가 동기라 스레드에서 부른다.

        Raises:
            RuntimeError: 그 큐를 받지 않았거나, 큐가 그 작업을 받지 않았다(부분 실패 index).
            큐 자체에 닿지 못하면 하부 클라이언트의 예외가 그대로 올라온다.
        """
        queue = self.queues[job.queue_name]
        if queue is None:
            # 조립할 때 이 큐를 주지 않았다. 앱이 스케줄 작업을 넣는 것 같은 실수를 여기서 막는다.
            raise RuntimeError(f"no queue for {job.queue_name}")
        failed = await asyncio.to_thread(queue.enqueue, [job.to_json()])
        if failed:
            raise RuntimeError(f"{job.queue_name} queue refused a job")
