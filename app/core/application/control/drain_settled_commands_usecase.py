"""application · Usecase — 유효 시각이 지난 명령을 만료로 확정하고, 끝난 명령을 DB 로 내린다. 와치독 워커가 부른다."""

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Awaitable, Callable

from pydantic import BaseModel

from app.common.clock import utc_now
from app.common.error import AppException, DeviceErrorCode
from app.core.ports.repositories.device_command_log_repository import DeviceCommandLogRepository
from app.core.ports.repositories.device_command_repository import DeviceCommandRepository

logger = logging.getLogger(__name__)

# 다른 쪽이 먼저 끝냈거나 이미 사라진 명령이라 만료로 확정할 것이 없는 경우다.
SKIPPABLE_CODES = (DeviceErrorCode.COMMAND_TRANSITION_FORBIDDEN, DeviceErrorCode.COMMAND_NOT_FOUND)


class DrainSettledCommandsResult(BaseModel):
    """한 번 깨어나 돈 결과 — 테스트가 그대로 잰다.

    세는 칸에는 기본값을 두지 않는다. 한 칸을 빠뜨린 채 만들면 조용히 0이 되지 않고 생성에서 터져야 한다.
    """

    rounds: int  # 돈 바퀴 수
    drained: int  # DB 에 새로 들어간 끝난 명령
    expired: int  # 만료로 확정한 명령
    elapsed_seconds: float  # 깨어나 있던 시간
    last_read: int  # 마지막 바퀴에 읽은 끝난 명령 수. 상한을 채웠다면 밀려 있는 것이다


class DrainSettledCommandsUsecase:
    """진행 중 저장소의 끝난 명령을 조금씩 DB 에 넣고, 넣은 것만 지운다.

    한 바퀴는 만료 확정 → 내리기 → 남은 간격만큼 쉬기다. 넣기가 실패하면 지우지 않아 다음 바퀴가
    같은 명령을 다시 넣고, 중복은 DB 가 거른다. 쉬는 간격은 읽은 양과 상관없이 같다 — DB 로 들어가는
    양을 초당 일정하게 두려는 것이다.
    """

    def __init__(
        self,
        device_command_repository: DeviceCommandRepository,
        device_command_log_repository: DeviceCommandLogRepository,
        *,
        batch: int,
        drain_period: timedelta,
        interval: timedelta,
        expire_grace: timedelta,
        clock: Callable[[], datetime] = utc_now,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ):
        self.device_command_repository = device_command_repository
        self.device_command_log_repository = device_command_log_repository
        self.batch = batch
        self.drain_period = drain_period
        self.interval = interval
        self.expire_grace = expire_grace
        self.clock = clock
        self.sleep = sleep

    async def execute(self, *, at: datetime) -> DrainSettledCommandsResult:
        """`drain_period` 동안 바퀴를 돌며 끝난 명령을 DB 로 내린다.

        1. 만료 확정은 첫 바퀴에 반드시 하고, 그 뒤로는 직전에 고른 수가 `batch` 를 가득 채웠을 때만 한다.
           밀린 것이 없는데 매 바퀴 저장소를 훑지 않기 위해서다
        2. 끝난 명령을 `batch` 만큼 읽어 DB 에 넣고, 예외 없이 돌아온 뒤에만 영수증으로 지운다
        3. 바퀴에 걸린 시간을 뺀 나머지 간격만큼 쉰다. 주어진 시간이 지나면 멈춘다

        Args:
            at: 점검 기준 시각. 처리 시각이 아니라 점검 작업이 만들어진 시각이다(여기서는 쓰지 않는다).
        Raises:
            만료 확정 중 저장소 오류는 그대로 올린다. 넣기 오류는 로그로 남기고 그 바퀴만 끝낸다.
        """
        started = self.clock()
        deadline = started + self.drain_period
        rounds = drained = expired = last_read = 0
        expire_next = True
        while True:
            round_started = self.clock()
            rounds += 1
            # 1
            if expire_next:
                picked, just_expired = self._expire_overdue()
                expired += just_expired
                expire_next = picked >= self.batch
            # 2
            settled = self.device_command_repository.read_settled(limit=self.batch)
            last_read = len(settled)
            if settled:
                try:
                    drained += self.device_command_log_repository.add_settled_many(
                        [item.command for item in settled]
                    )
                except Exception:
                    logger.exception(
                        "끝난 명령을 DB 에 넣지 못했다. 지우지 않고 다음 바퀴가 다시 넣는다: %d건",
                        len(settled),
                    )
                else:
                    self.device_command_repository.forget_settled([item.receipt for item in settled])
            # 3
            spent = (self.clock() - round_started).total_seconds()
            await self.sleep(max(0.0, self.interval.total_seconds() - spent))
            if self.clock() >= deadline:
                break

        result = DrainSettledCommandsResult(
            rounds=rounds,
            drained=drained,
            expired=expired,
            elapsed_seconds=(self.clock() - started).total_seconds(),
            last_read=last_read,
        )
        logger.info(
            "끝난 명령 DB 로 내리기",
            extra={
                "_obs": {
                    "event": "settled_commands_drained",
                    "log_group": "control",
                    "payload": {
                        "at": at.isoformat(),
                        "rounds": result.rounds,
                        "drained": result.drained,
                        "expired": result.expired,
                        "elapsed_seconds": result.elapsed_seconds,
                        "last_read": result.last_read,
                    },
                }
            },
        )
        return result

    def _expire_overdue(self) -> tuple[int, int]:
        """유효 시각 + 여유가 지난 명령을 만료로 확정한다. 고른 수와 실제로 확정한 수를 준다."""
        now = self.clock()
        overdue = self.device_command_repository.find_overdue(
            expired_before=now - self.expire_grace, limit=self.batch
        )
        count = 0
        for command in overdue:
            try:
                self.device_command_repository.update(command.id, lambda entity: entity.expire(now=now))
            except AppException as exc:
                if exc.error_code not in SKIPPABLE_CODES:
                    raise
                continue
            count += 1
        return len(overdue), count
