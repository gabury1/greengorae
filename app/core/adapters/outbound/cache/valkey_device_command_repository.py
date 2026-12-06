"""Valkey 로 `DeviceCommandRepository` 의 진행 중 명령 슬롯을 구현하는 어댑터."""

from datetime import datetime, timedelta
from typing import Callable, Optional, Sequence
from uuid import UUID

import valkey

from app.common.error import AppException, DeviceErrorCode
from app.core.adapters.outbound.cache.valkey_device_command_fields import (
    decode_fields,
    from_fields,
    to_fields,
)
from app.core.domain.models.device.device_command import DeviceCommand
from app.core.domain.models.device.enums.command_source import CommandSource
from app.core.domain.models.device.enums.command_status import CommandStatus
from app.core.domain.models.device.enums.command_type import CommandType
from app.core.ports.external.cache_keys import (
    UNSENT_KEY,
    ack_key,
    command_key,
    hub_open_key,
    latest_key,
    open_set_key,
    settled_stream_key,
    shard_names,
    shard_of,
    sort_key,
    sort_time,
    tick_key,
)
from app.core.ports.repositories.device_command_repository import DeviceCommandRepository, SettledCommand

OPEN_TTL_SECONDS = int(timedelta(hours=24).total_seconds())
SETTLED_TTL_SECONDS = int(timedelta(minutes=15).total_seconds())
ACK_TTL_SECONDS = int(timedelta(minutes=30).total_seconds())
HUB_OPEN_TTL_SECONDS = int(timedelta(hours=1).total_seconds())
LATEST_TTL_SECONDS = int(timedelta(hours=1).total_seconds())
TICK_TTL_SECONDS = int(timedelta(minutes=15).total_seconds())

# 읽고 고치는 사이 남이 먼저 쓰면 처음부터 다시 읽는다. 그래도 이만큼 지면 포기한다.
UPDATE_ATTEMPTS = 5

# KEYS: 본문, open / ARGV: 수명, id, open 점수, 칸들…. 이미 있으면 아무것도 안 하고 0.
CREATE_SCRIPT = """
if redis.call('EXISTS', KEYS[1]) == 1 then return 0 end
redis.call('HSET', KEYS[1], 'ver', 1, unpack(ARGV, 4))
redis.call('EXPIRE', KEYS[1], ARGV[1])
redis.call('ZADD', KEYS[2], ARGV[3], ARGV[2])
return 1
"""

# KEYS: 본문, settled 스트림, open / ARGV: 읽을 때의 ver, 끝남 여부, id, 진행 중 수명, 끝난 뒤 수명, 칸들….
# 본문이 없으면 -1, ver 가 다르면 0, 썼으면 1. 끝났다는 표시는 처음 끝날 때만 스트림에 넣는다.
SAVE_SCRIPT = """
local current = redis.call('HGET', KEYS[1], 'ver')
if not current then return -1 end
if current ~= ARGV[1] then return 0 end
local was_settled = redis.call('HGET', KEYS[1], 'settled')
redis.call('DEL', KEYS[1])
redis.call('HSET', KEYS[1], 'ver', tonumber(current) + 1, unpack(ARGV, 6))
if ARGV[2] == '1' then
  redis.call('HSET', KEYS[1], 'settled', 1)
  redis.call('EXPIRE', KEYS[1], ARGV[5])
  if not was_settled then
    redis.call('XADD', KEYS[2], '*', unpack(ARGV, 6))
    redis.call('ZREM', KEYS[3], ARGV[3])
  end
else
  redis.call('EXPIRE', KEYS[1], ARGV[4])
end
return 1
"""

# KEYS: 본문 / ARGV: sent_at. PENDING 일 때만 SENT 로 적고 1, 아니면 0.
MARK_SENT_SCRIPT = """
if redis.call('HGET', KEYS[1], 'status') ~= 'PENDING' then return 0 end
redis.call('HSET', KEYS[1], 'status', 'SENT', 'sent_at', ARGV[1])
redis.call('HINCRBY', KEYS[1], 'ver', 1)
return 1
"""

# KEYS: 키 / ARGV: 값, 수명. 지금 값이 없거나 새 값보다 작을 때만 바꾼다. 글자 비교가 곧 정렬 키 비교다.
SET_IF_GREATER_SCRIPT = """
local current = redis.call('GET', KEYS[1])
if (not current) or current < ARGV[1] then
  redis.call('SET', KEYS[1], ARGV[1], 'EX', ARGV[2])
  return 1
end
return 0
"""


class ValkeyDeviceCommandRepository(DeviceCommandRepository):
    def __init__(self, client: valkey.Valkey, *, command_ttl_seconds: int = 600):
        self.client = client
        self.command_ttl = timedelta(seconds=command_ttl_seconds)
        self.create_script = client.register_script(CREATE_SCRIPT)
        self.save_script = client.register_script(SAVE_SCRIPT)
        self.mark_sent_script = client.register_script(MARK_SENT_SCRIPT)
        self.set_if_greater_script = client.register_script(SET_IF_GREATER_SCRIPT)

    @classmethod
    def from_url(cls, url: str, *, command_ttl_seconds: int = 600) -> "ValkeyDeviceCommandRepository":
        return cls(valkey.Valkey.from_url(url), command_ttl_seconds=command_ttl_seconds)

    def create(self, command: DeviceCommand) -> DeviceCommand:
        """명령 하나를 만든다. 포트 docstring 참조."""
        return self.create_many([command])[0]

    def create_many(self, commands: Sequence[DeviceCommand]) -> list[DeviceCommand]:
        """파이프라인 한 번에 명령마다 본문과 곁 키들을 싣는다. 이미 있던 id 는 저장된 것을 읽어 준다.

        유효 시각이 없는 명령은 만든 시각 + 명령 유효 시간으로 채운다. Postgres 구현이 INSERT 에서 하는 일이다.
        """
        if not commands:
            return []
        commands = [self._with_expiry(command) for command in commands]
        pipeline = self.client.pipeline(transaction=False)
        positions: list[int] = []
        queued = 0
        for command in commands:
            positions.append(queued)
            queued += self._queue_create(pipeline, command)
        results = pipeline.execute()

        existing_ids = [
            command.id for command, position in zip(commands, positions) if int(results[position]) == 0
        ]
        stored_by_id = {stored.id: stored for stored in self.find_many(existing_ids)}
        return [stored_by_id.get(command.id, command) for command in commands]

    def _with_expiry(self, command: DeviceCommand) -> DeviceCommand:
        """유효 시각이 비어 있으면 채운 사본을 준다."""
        if command.expires_at is not None:
            return command
        return command.model_copy(update={"expires_at": command.created_at + self.command_ttl})

    def _queue_create(self, pipeline, command: DeviceCommand) -> int:
        """한 명령의 쓰기를 파이프라인에 싣고, 실은 명령 수를 준다. 첫 번째가 만들기 스크립트다."""
        self.create_script(
            keys=[command_key(command.id), open_set_key(shard_of(command.id))],
            args=[OPEN_TTL_SECONDS, str(command.id), command.expires_at.timestamp(), *to_fields(command)],
            client=pipeline,
        )
        queued = 1
        if command.hub_mac is not None and command.cmd_id is not None:
            pipeline.set(ack_key(command.hub_mac, command.cmd_id), str(command.id), ex=ACK_TTL_SECONDS)
            queued += 1
        target_field = DeviceCommand.TARGET_BY_TYPE[command.command_type]
        target_id = getattr(command, target_field)
        if target_id is not None:
            self.set_if_greater_script(
                keys=[latest_key(target_id, command.command_type)],
                args=[sort_key(command.created_at, command.id), LATEST_TTL_SECONDS],
                client=pipeline,
            )
            queued += 1
        if command.tick_at is not None and command.aircon_id is not None:
            self.set_if_greater_script(
                keys=[tick_key(command.aircon_id)],
                args=[sort_key(command.tick_at, command.id), TICK_TTL_SECONDS],
                client=pipeline,
            )
            queued += 1
        if target_field == "hub_id" and command.hub_id is not None:
            hub_key = hub_open_key(command.hub_id, command.command_type)
            pipeline.sadd(hub_key, str(command.id))
            pipeline.expire(hub_key, HUB_OPEN_TTL_SECONDS)
            queued += 2
        if command.source is not CommandSource.AUTO:
            pipeline.zadd(UNSENT_KEY, {str(command.id): command.created_at.timestamp()})
            queued += 1
        return queued

    def find(self, command_id: UUID, *, for_update: bool = False) -> Optional[DeviceCommand]:
        """본문 해시 하나를 읽는다. `for_update` 는 받기만 한다 — 잠금이 없고, 쓸 때 판 번호(`ver`)가 충돌을 가린다."""
        raw = self.client.hgetall(command_key(command_id))
        if not raw:
            return None
        return from_fields(decode_fields(raw))

    def find_many(self, command_ids: Sequence[UUID]) -> list[DeviceCommand]:
        """파이프라인 한 번으로 읽는다. 없는 id 는 빠진다."""
        return [command for command in self._read_bodies(command_ids) if command is not None]

    def _read_bodies(self, command_ids: Sequence[UUID]) -> list[Optional[DeviceCommand]]:
        """id 마다 본문을 읽어 같은 차례로 준다. 없으면 그 자리가 `None` 이다."""
        if not command_ids:
            return []
        pipeline = self.client.pipeline(transaction=False)
        for command_id in command_ids:
            pipeline.hgetall(command_key(command_id))
        return [from_fields(decode_fields(raw)) if raw else None for raw in pipeline.execute()]

    def mark_sent_many(self, command_ids: Sequence[UUID], *, now: datetime) -> int:
        """파이프라인 한 번에 일괄 SENT 스크립트를 id 마다 싣는다. 바꾼 수를 준다."""
        if not command_ids:
            return 0
        pipeline = self.client.pipeline(transaction=False)
        for command_id in command_ids:
            self.mark_sent_script(keys=[command_key(command_id)], args=[now.isoformat()], client=pipeline)
        return sum(int(changed) for changed in pipeline.execute())

    def update(self, command_id: UUID, mutate: Callable[[DeviceCommand], None]) -> DeviceCommand:
        """읽기 → `mutate` → 판 번호가 같을 때만 쓰기. 어긋나면 처음부터 다시 읽는다. 포트 docstring 참조.

        Raises:
            AppException: 대상이 없으면 DeviceErrorCode.COMMAND_NOT_FOUND. `mutate` 가 던진 예외는 그대로 올린다.
            RuntimeError: `UPDATE_ATTEMPTS` 번 읽어도 그때마다 남이 먼저 써서 못 썼으면.
        """
        key = command_key(command_id)
        shard = shard_of(command_id)
        for _ in range(UPDATE_ATTEMPTS):
            raw = self.client.hgetall(key)
            if not raw:
                raise AppException(DeviceErrorCode.COMMAND_NOT_FOUND)
            fields = decode_fields(raw)
            command = from_fields(fields)
            mutate(command)
            saved = int(
                self.save_script(
                    keys=[key, settled_stream_key(shard), open_set_key(shard)],
                    args=[
                        fields["ver"],
                        "1" if command.is_settled() else "0",
                        str(command.id),
                        OPEN_TTL_SECONDS,
                        SETTLED_TTL_SECONDS,
                        *to_fields(command),
                    ],
                )
            )
            if saved == 1:
                return command
            if saved == -1:
                raise AppException(DeviceErrorCode.COMMAND_NOT_FOUND)
        raise RuntimeError(f"명령 {command_id} 을 {UPDATE_ATTEMPTS}번 읽고 고쳤으나 매번 남이 먼저 썼다")

    def has_newer(self, command: DeviceCommand) -> bool:
        """같은 대상 · 종류의 최신 정렬 키가 이 명령의 것보다 큰가."""
        target_id = getattr(command, DeviceCommand.TARGET_BY_TYPE[command.command_type])
        latest = self.client.get(latest_key(target_id, command.command_type))
        if latest is None:
            return False
        return latest.decode() > sort_key(command.created_at, command.id)

    def find_latest(self, *, hub_mac: str, cmd_id: int, for_update: bool = False) -> Optional[DeviceCommand]:
        """ack 키 → 명령 id → 본문. 키가 없거나 본문이 없으면 `None`. `for_update` 는 `find` 와 같다."""
        found = self.client.get(ack_key(hub_mac, cmd_id))
        if found is None:
            return None
        return self.find(UUID(found.decode()))

    def find_open(self, *, hub_id: UUID, command_type: CommandType) -> list[DeviceCommand]:
        """허브 · 종류의 진행 중 집합을 읽어 아직 안 끝난 것만 준다. 끝났거나 본문이 없는 id 는 집합에서 뺀다.

        Raises:
            ValueError: 이 종류의 대상 칸이 `hub_id` 가 아니면.
        """
        if DeviceCommand.TARGET_BY_TYPE[command_type] != "hub_id":
            raise ValueError(f"허브가 대상인 종류가 아니다: {command_type.value}")
        key = hub_open_key(hub_id, command_type)
        ids = [UUID(member.decode()) for member in self.client.smembers(key)]
        alive: list[DeviceCommand] = []
        stale: list[str] = []
        for command_id, command in zip(ids, self._read_bodies(ids)):
            if command is None or command.is_settled():
                stale.append(str(command_id))
            else:
                alive.append(command)
        if stale:
            self.client.srem(key, *stale)
        return alive

    def find_scheduled_since(self, *, aircon_ids: Sequence[UUID], tick_at: datetime) -> list[DeviceCommand]:
        """에어컨마다 가장 나중 틱을 읽어 경계와 같거나 나중인 것의 명령을 준다."""
        if not aircon_ids:
            return []
        pipeline = self.client.pipeline(transaction=False)
        for aircon_id in aircon_ids:
            pipeline.get(tick_key(aircon_id))
        boundary = sort_time(tick_at)
        ids: list[UUID] = []
        for value in pipeline.execute():
            if value is None:
                continue
            when, _, command_id = value.decode().partition("|")
            if when >= boundary:
                ids.append(UUID(command_id))
        return self.find_many(ids)

    def find_unsent(self, *, created_after: datetime, created_before: datetime) -> list[DeviceCommand]:
        """unsent 의 그 구간 id 를 읽어 PENDING 이고 자동이 아닌 것만 준다. 아닌 id 는 unsent 에서 뺀다."""
        members = self.client.zrangebyscore(
            UNSENT_KEY, created_after.timestamp(), f"({created_before.timestamp()}"
        )
        ids = [UUID(member.decode()) for member in members]
        found: list[DeviceCommand] = []
        stale: list[str] = []
        for command_id, command in zip(ids, self._read_bodies(ids)):
            if command is None or command.status is not CommandStatus.PENDING:
                stale.append(str(command_id))
            elif command.source is not CommandSource.AUTO:
                found.append(command)
        if stale:
            self.client.zrem(UNSENT_KEY, *stale)
        return found

    def read_settled(self, *, limit: int) -> list[SettledCommand]:
        """조각마다 스트림 앞쪽을 파이프라인 한 번으로 읽어 합친다. 영수증은 `조각:스트림 항목 id` 다."""
        if limit <= 0:
            return []
        settled: list[SettledCommand] = []
        for shard, entries in self._read_across_shards(
            limit,
            lambda pipeline, shard, count: pipeline.xrange(settled_stream_key(shard), "-", "+", count=count),
        ):
            for entry_id, fields in entries:
                receipt = f"{shard}:{entry_id.decode()}"
                settled.append(SettledCommand(command=from_fields(decode_fields(fields)), receipt=receipt))
        return settled[:limit]

    def _read_across_shards(self, limit: int, queue_read) -> list[tuple[str, list]]:
        """조각마다 고르게 나눠 읽고, 그래서 모자라면 할당량을 채운 조각만 `limit` 만큼 다시 읽는다.

        한 조각에서 처음부터 `limit` 만큼 읽으면 버릴 것까지 실어 온다. 다시 읽기는 명령이 몇 조각에
        몰려 있거나 얼마 안 남았을 때만 일어난다.

        Args:
            limit: 모두 합쳐 필요한 개수.
            queue_read: `(pipeline, 조각, 개수)` 를 받아 그 조각의 읽기를 파이프라인에 싣는 함수.
        Returns:
            조각 이름과 그 조각에서 읽은 항목들. 합이 `limit` 을 넘을 수 있어 부르는 쪽이 자른다.
        """
        shards = shard_names()
        per_shard = -(-limit // len(shards))
        entries_by_shard = self._read_shards(shards, per_shard, queue_read)
        total = sum(len(entries) for entries in entries_by_shard.values())
        full = [shard for shard in shards if len(entries_by_shard[shard]) >= per_shard]
        if total < limit and full:
            entries_by_shard.update(self._read_shards(full, limit, queue_read))
        return [(shard, entries_by_shard[shard]) for shard in shards]

    def _read_shards(self, shards: Sequence[str], count: int, queue_read) -> dict[str, list]:
        """주어진 조각들을 파이프라인 한 번으로 읽는다."""
        pipeline = self.client.pipeline(transaction=False)
        for shard in shards:
            queue_read(pipeline, shard, count)
        return dict(zip(shards, pipeline.execute()))

    def forget_settled(self, receipts: Sequence[str]) -> None:
        """영수증을 조각별로 묶어 `XDEL` 한다. 없는 항목은 `XDEL` 이 조용히 넘긴다.

        Raises:
            ValueError: 영수증이 `조각:항목 id` 모양이 아니면.
        """
        entry_ids_by_shard: dict[str, list[str]] = {}
        for receipt in receipts:
            shard, separator, entry_id = receipt.partition(":")
            if not separator or shard not in shard_names():
                raise ValueError(f"영수증 모양이 아니다: {receipt}")
            entry_ids_by_shard.setdefault(shard, []).append(entry_id)
        if not entry_ids_by_shard:
            return
        pipeline = self.client.pipeline(transaction=False)
        for shard, entry_ids in entry_ids_by_shard.items():
            pipeline.xdel(settled_stream_key(shard), *entry_ids)
        pipeline.execute()

    def find_overdue(self, *, expired_before: datetime, limit: int) -> list[DeviceCommand]:
        """조각마다 open 에서 점수가 그 시각보다 작은 id 를 읽고 본문을 준다. 본문이 없는 id 는 open 에서 뺀다."""
        if limit <= 0:
            return []
        overdue: list[DeviceCommand] = []
        for shard, members in self._read_across_shards(
            limit,
            lambda pipeline, shard, count: pipeline.zrangebyscore(
                open_set_key(shard), "-inf", f"({expired_before.timestamp()}", start=0, num=count
            ),
        ):
            ids = [UUID(member.decode()) for member in members]
            missing: list[str] = []
            for command_id, command in zip(ids, self._read_bodies(ids)):
                if command is None:
                    missing.append(str(command_id))
                else:
                    overdue.append(command)
            if missing:
                self.client.zrem(open_set_key(shard), *missing)
        return overdue[:limit]
