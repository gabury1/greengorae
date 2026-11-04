"""domain · Service — 명령 행을 기록하고 커밋한 뒤 제어 워커에게 넘긴다. 기록하는 명령의 길 하나."""

import logging

from app.core.domain.models.device.device_command import DeviceCommand
from app.core.ports.contracts.control_job import ManualControlJob
from app.core.ports.external.job_queue import JobQueue
from app.core.ports.repositories.device_command_repository import DeviceCommandRepository

logger = logging.getLogger(__name__)


class CommandDispatchService:
    """수동 제어 · 설정 · 화이트리스트 명령이 모두 이 길로 나간다. 보내는 일은 제어 워커가 한다.

    번호는 부르는 쪽이 행을 만들 때(`DeviceCommand.issue(cmd_id=)`) 이미 정해져 있다. 큐에는 행의
    id 만 넣고, 무엇을 보낼지는 제어 워커가 행을 읽어 정한다.
    """

    def __init__(self, *, device_command_repository: DeviceCommandRepository, job_queue: JobQueue):
        self.device_command_repository = device_command_repository
        self.job_queue = job_queue

    async def dispatch(self, command: DeviceCommand) -> DeviceCommand:
        """행을 넣고(커밋) 그 id 를 수동 명령 큐에 넣는다. 저장된 행을 돌려준다.

        큐에 못 넣어도 예외를 올리지 않는다. 기록은 이미 있고, 안 나간 명령은 와치독이 다시 넣는다.
        그래서 부르는 쪽은 늘 「접수됨」으로 답할 수 있다.
        """
        stored = self.device_command_repository.create(command)
        try:
            await self.job_queue.enqueue(ManualControlJob(command_id=stored.id))
        except Exception as exc:
            logger.error(
                "command enqueue failed: %s",
                exc,
                extra={
                    "_obs": {
                        "event": "command_enqueue_failed",
                        "log_group": "control",
                        "payload": {"command_id": str(stored.id), "error_type": type(exc).__name__},
                    }
                },
            )
        return stored
