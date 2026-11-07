"""application · Usecase — 기록만 되고 안 나간 명령을 수동 명령 큐에 다시 넣는다. 와치독 워커가 부른다."""

import logging
from datetime import datetime, timedelta
from typing import Callable

from pydantic import BaseModel

from app.common.clock import utc_now
from app.core.ports.contracts.control_job import ManualControlJob
from app.core.ports.external.job_queue import JobQueue
from app.core.ports.repositories.device_command_repository import DeviceCommandRepository

logger = logging.getLogger(__name__)


class RequeueUnsentCommandsResult(BaseModel):
    """점검 한 번이 무엇을 했는지 — 테스트가 그대로 잰다.

    세는 칸에는 기본값을 두지 않는다. 한 칸을 빠뜨린 채 만들면 조용히 0이 되지 않고 생성에서 터져야 한다.
    """

    found: int  # 창 안에서 고른 PENDING 수동 · 설정 · 화이트리스트 명령
    requeued: int  # 수동 명령 큐에 다시 넣은 명령. 보내는 것은 제어 워커다
    skipped_one_shot: int  # 두 번 닿으면 안 되는 종류(재부팅 · 리셋)라 넣지 않은 명령
    skipped_expired: int  # 점검 기준 시각에 이미 만료라 넣지 않은 명령
    stale: bool = False  # 점검 작업이 너무 오래돼 고르지 않았다


class RequeueUnsentCommandsUsecase:
    """기록은 됐는데 큐에 못 넣었거나, 제어 워커가 보내기 전에 죽은 명령을 메운다.

    자동 명령은 고르지 않는다. 그 묶음 메시지가 다시 와서 보낸다(저장소 `find_unsent`).
    다시 넣은 작업이 처음 작업과 겹쳐도 제어 워커는 PENDING 일 때만 보내므로 한 번 나간다.
    """

    def __init__(
        self,
        device_command_repository: DeviceCommandRepository,
        *,
        job_queue: JobQueue,
        requeue_after: timedelta,
        command_ttl: timedelta,
        max_age: timedelta,
        clock: Callable[[], datetime] = utc_now,
    ):
        self.device_command_repository = device_command_repository
        self.job_queue = job_queue
        self.requeue_after = requeue_after
        self.command_ttl = command_ttl
        self.max_age = max_age
        self.clock = clock

    async def execute(self, *, at: datetime) -> RequeueUnsentCommandsResult:
        """`at` 기준으로 안 나간 명령을 골라 수동 명령 큐에 같은 id 로 다시 넣는다.

        1. `max_age` 보다 오래된 점검은 고르지 않는다. 와치독 워커가 멈췄다 살아나 밀린 통이
           한꺼번에 와도, 같은 명령을 통마다 넣지 않는다
        2. `at - command_ttl` 부터 `at - requeue_after` 앞까지 기록된 PENDING 을 고른다. 유효 시간보다
           먼저 기록된 행은 이미 만료이고, `requeue_after` 가 안 된 행은 처음 작업이 아직 가는 중일 수 있다
        3. 기준 시각에 만료인 것과 두 번 닿으면 안 되는 종류는 넣지 않고, 나머지는 하나씩 넣는다

        Raises:
            큐에 넣지 못하면 그대로 올린다. 남은 명령은 PENDING 그대로라 다음 점검이 다시 고른다.
        """
        # 1
        age = self.clock() - at
        if age > self.max_age:
            logger.warning(
                "watchdog job stale: at=%s age=%s",
                at.isoformat(),
                age,
                extra={
                    "_obs": {
                        "event": "watchdog_job_stale",
                        "log_group": "control",
                        "payload": {"at": at.isoformat(), "age_seconds": age.total_seconds()},
                    }
                },
            )
            return RequeueUnsentCommandsResult(
                found=0, requeued=0, skipped_one_shot=0, skipped_expired=0, stale=True
            )

        # 2
        commands = self.device_command_repository.find_unsent(
            created_after=at - self.command_ttl, created_before=at - self.requeue_after
        )

        # 3
        requeued = skipped_one_shot = skipped_expired = 0
        for command in commands:
            if command.is_expired(at):
                skipped_expired += 1
            elif not command.is_safe_to_repeat():
                skipped_one_shot += 1
            else:
                await self.job_queue.enqueue(ManualControlJob(command_id=command.id))
                requeued += 1

        result = RequeueUnsentCommandsResult(
            found=len(commands),
            requeued=requeued,
            skipped_one_shot=skipped_one_shot,
            skipped_expired=skipped_expired,
        )
        logger.info(
            "안 나간 명령 다시 넣기",
            extra={
                "_obs": {
                    "event": "unsent_commands_requeued",
                    "log_group": "control",
                    "payload": {
                        "at": at.isoformat(),
                        "found": result.found,
                        "requeued": result.requeued,
                        "skipped_one_shot": result.skipped_one_shot,
                        "skipped_expired": result.skipped_expired,
                    },
                }
            },
        )
        return result
