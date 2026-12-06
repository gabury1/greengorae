"""`DrainSettledCommandsUsecase` — 만료 확정과 끝난 명령 내리기. 진행 중 저장소는 프로세스 안 대역이다."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from app.core.application.control.drain_settled_commands_usecase import DrainSettledCommandsUsecase
from app.core.domain.models.device.device_command import DeviceCommand
from app.core.domain.models.device.enums import CommandSource, CommandType
from tests.in_memory_device_command_repository import InMemoryDeviceCommandRepository

T0 = datetime(2026, 12, 1, 3, 0, tzinfo=UTC)
GRACE = timedelta(seconds=300)


class _Clock:
    """잠자면 그만큼 시간이 흐르는 시계 — 실제로 기다리지 않고 도는 시간을 잰다."""

    def __init__(self) -> None:
        self.now = T0
        self.slept: list[float] = []

    def __call__(self) -> datetime:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += timedelta(seconds=max(seconds, 0.001))


class _LogRepository:
    def __init__(self, *, fails: bool = False) -> None:
        self.fails = fails
        self.added: list[DeviceCommand] = []
        self.calls: list[int] = []

    def add_settled_many(self, commands) -> int:
        self.calls.append(len(commands))
        if self.fails:
            raise RuntimeError("db down")
        self.added.extend(commands)
        return len(commands)


def _command(number: int, *, ttl: timedelta = timedelta(minutes=10)) -> DeviceCommand:
    return DeviceCommand.issue(
        command_type=CommandType.HUB_STATUS,
        payload={},
        source=CommandSource.SYSTEM,
        now=T0,
        ttl=ttl,
        hub_id=uuid4(),
        cmd_id=number,
    )


def _acked(store: InMemoryDeviceCommandRepository, number: int) -> DeviceCommand:
    command = store.create(_command(number))
    return store.update(command.id, lambda c: (c.mark_sent(now=T0), c.mark_acked(now=T0)))


def _usecase(store, log, clock, *, batch=250, period=0.5, interval=1.0) -> DrainSettledCommandsUsecase:
    return DrainSettledCommandsUsecase(
        store,
        log,
        batch=batch,
        drain_period=timedelta(seconds=period),
        interval=timedelta(seconds=interval),
        expire_grace=GRACE,
        clock=clock,
        sleep=clock.sleep,
    )


@pytest.mark.asyncio
async def test_only_what_went_into_the_db_is_forgotten() -> None:
    store, log, clock = InMemoryDeviceCommandRepository(), _LogRepository(), _Clock()
    _acked(store, 1)
    _acked(store, 2)

    result = await _usecase(store, log, clock).execute(at=T0)

    assert result.drained == 2
    assert len(log.added) == 2
    assert store.read_settled(limit=10) == []


@pytest.mark.asyncio
async def test_a_failed_insert_keeps_the_receipts_for_the_next_round() -> None:
    store, log, clock = InMemoryDeviceCommandRepository(), _LogRepository(fails=True), _Clock()
    _acked(store, 1)

    result = await _usecase(store, log, clock, period=3.0).execute(at=T0)

    assert result.drained == 0
    assert result.rounds >= 2
    assert len(store.read_settled(limit=10)) == 1
    assert len(log.calls) == result.rounds


@pytest.mark.asyncio
async def test_a_command_still_inside_the_grace_is_not_expired() -> None:
    store, log, clock = InMemoryDeviceCommandRepository(), _LogRepository(), _Clock()
    command = store.create(_command(1))
    clock.now = command.expires_at + GRACE - timedelta(seconds=1)

    result = await _usecase(store, log, clock).execute(at=clock.now)

    assert result.expired == 0
    assert store.find(command.id).status.value == "PENDING"


@pytest.mark.asyncio
async def test_an_expired_command_is_settled_and_drained_in_the_same_run() -> None:
    store, log, clock = InMemoryDeviceCommandRepository(), _LogRepository(), _Clock()
    command = store.create(_command(1))
    clock.now = command.expires_at + GRACE + timedelta(seconds=1)

    result = await _usecase(store, log, clock).execute(at=clock.now)

    assert result.expired == 1
    assert [c.id for c in log.added] == [command.id]
    assert log.added[0].status.value == "EXPIRED"


@pytest.mark.asyncio
async def test_a_command_finished_by_someone_else_is_skipped_quietly() -> None:
    store, log, clock = InMemoryDeviceCommandRepository(), _LogRepository(), _Clock()
    command = store.create(_command(1))
    clock.now = command.expires_at + GRACE + timedelta(seconds=1)
    original = store.find_overdue

    def stale_pick(**kwargs):
        picked = original(**kwargs)
        store.update(command.id, lambda c: (c.mark_sent(now=T0), c.mark_acked(now=T0)))
        return picked

    store.find_overdue = stale_pick

    result = await _usecase(store, log, clock).execute(at=clock.now)

    assert result.expired == 0
    assert [c.status.value for c in log.added] == ["ACKED"]


@pytest.mark.asyncio
async def test_one_round_never_puts_more_than_the_batch() -> None:
    store, log, clock = InMemoryDeviceCommandRepository(), _LogRepository(), _Clock()
    for number in range(1, 8):
        _acked(store, number)

    result = await _usecase(store, log, clock, batch=3, period=0.5).execute(at=T0)

    assert result.rounds == 1
    assert log.calls == [3]
    assert result.last_read == 3
    assert len(store.read_settled(limit=10)) == 4


@pytest.mark.asyncio
async def test_it_rests_the_rest_of_the_interval_even_when_the_batch_was_full() -> None:
    store, log, clock = InMemoryDeviceCommandRepository(), _LogRepository(), _Clock()
    for number in range(1, 5):
        _acked(store, number)

    await _usecase(store, log, clock, batch=2, period=0.5, interval=1.0).execute(at=T0)

    assert clock.slept == [1.0]


@pytest.mark.asyncio
async def test_it_stops_once_the_given_time_has_passed() -> None:
    store, log, clock = InMemoryDeviceCommandRepository(), _LogRepository(), _Clock()

    result = await _usecase(store, log, clock, period=5.0, interval=1.0).execute(at=T0)

    assert result.rounds == 5
    assert result.elapsed_seconds == pytest.approx(5.0)


@pytest.mark.asyncio
async def test_overdue_commands_are_looked_up_again_only_after_a_full_batch() -> None:
    store, log, clock = InMemoryDeviceCommandRepository(), _LogRepository(), _Clock()
    lookups: list[int] = []
    original = store.find_overdue

    def counting(**kwargs):
        lookups.append(1)
        return original(**kwargs)

    store.find_overdue = counting

    await _usecase(store, log, clock, period=4.0, interval=1.0).execute(at=T0)

    assert len(lookups) == 1
