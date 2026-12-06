"""`DeviceCommandRepository` 의 진행 중 명령 슬롯을 프로세스 안에서 흉내 내는 테스트 대역.

Valkey 구현과 같은 계약(`tests/unit/test_device_command_cache_contract.py`)을 돈다. 판 번호로 충돌을 가르는
흐름까지 같게 따라 해서, 어긋나면 다시 읽는 갈래도 같은 모양으로 드러난다. 수명(TTL)은 흉내 내지 않는다.
"""

from __future__ import annotations

import threading
from datetime import datetime, timedelta
from typing import Callable, Optional, Sequence
from uuid import UUID

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device.device_command import DeviceCommand
from app.core.domain.models.device.enums.command_source import CommandSource
from app.core.domain.models.device.enums.command_status import CommandStatus
from app.core.domain.models.device.enums.command_type import CommandType
from app.core.ports.external.cache_keys import sort_key, sort_time
from app.core.ports.repositories.device_command_repository import DeviceCommandRepository, SettledCommand

UPDATE_ATTEMPTS = 5


class InMemoryDeviceCommandRepository(DeviceCommandRepository):
    def __init__(self, *, command_ttl_seconds: int = 600) -> None:
        self.command_ttl = timedelta(seconds=command_ttl_seconds)
        self.lock = threading.RLock()
        self.bodies: dict[UUID, DeviceCommand] = {}
        self.versions: dict[UUID, int] = {}
        self.open_scores: dict[UUID, float] = {}
        self.settled_ids: set[UUID] = set()
        self.settled_queue: list[tuple[str, DeviceCommand]] = []
        self.receipt_count = 0
        self.ack_ids: dict[tuple[str, int], UUID] = {}
        self.latest: dict[tuple[UUID, CommandType], str] = {}
        self.ticks: dict[UUID, str] = {}
        self.hub_open: dict[tuple[UUID, CommandType], set[UUID]] = {}
        self.unsent: dict[UUID, float] = {}

    def create(self, command: DeviceCommand) -> DeviceCommand:
        return self.create_many([command])[0]

    def create_many(self, commands: Sequence[DeviceCommand]) -> list[DeviceCommand]:
        stored: list[DeviceCommand] = []
        with self.lock:
            for command in commands:
                if command.id in self.bodies:
                    stored.append(self.bodies[command.id].model_copy(deep=True))
                    continue
                if command.expires_at is None:
                    command = command.model_copy(update={"expires_at": command.created_at + self.command_ttl})
                self.bodies[command.id] = command.model_copy(deep=True)
                self.versions[command.id] = 1
                self.open_scores[command.id] = command.expires_at.timestamp()
                if command.hub_mac is not None and command.cmd_id is not None:
                    self.ack_ids[(self.mac_key(command.hub_mac), command.cmd_id)] = command.id
                target_id = getattr(command, DeviceCommand.TARGET_BY_TYPE[command.command_type])
                if target_id is not None:
                    key = (target_id, command.command_type)
                    value = sort_key(command.created_at, command.id)
                    self.latest[key] = max(self.latest.get(key, value), value)
                if command.tick_at is not None and command.aircon_id is not None:
                    value = sort_key(command.tick_at, command.id)
                    self.ticks[command.aircon_id] = max(self.ticks.get(command.aircon_id, value), value)
                if DeviceCommand.TARGET_BY_TYPE[command.command_type] == "hub_id" and command.hub_id:
                    self.hub_open.setdefault((command.hub_id, command.command_type), set()).add(command.id)
                if command.source is not CommandSource.AUTO:
                    self.unsent[command.id] = command.created_at.timestamp()
                stored.append(command.model_copy(deep=True))
        return stored

    @staticmethod
    def mac_key(hub_mac: str) -> str:
        return hub_mac.strip().replace(":", "").lower()

    def find(self, command_id: UUID, *, for_update: bool = False) -> Optional[DeviceCommand]:
        with self.lock:
            body = self.bodies.get(command_id)
            return body.model_copy(deep=True) if body is not None else None

    def find_many(self, command_ids: Sequence[UUID]) -> list[DeviceCommand]:
        with self.lock:
            return [self.bodies[i].model_copy(deep=True) for i in command_ids if i in self.bodies]

    def mark_sent_many(self, command_ids: Sequence[UUID], *, now: datetime) -> int:
        changed = 0
        with self.lock:
            for command_id in command_ids:
                body = self.bodies.get(command_id)
                if body is not None and body.status is CommandStatus.PENDING:
                    body.status = CommandStatus.SENT
                    body.sent_at = now
                    self.versions[command_id] += 1
                    changed += 1
        return changed

    def update(self, command_id: UUID, mutate: Callable[[DeviceCommand], None]) -> DeviceCommand:
        for _ in range(UPDATE_ATTEMPTS):
            with self.lock:
                body = self.bodies.get(command_id)
                if body is None:
                    raise AppException(DeviceErrorCode.COMMAND_NOT_FOUND)
                command = body.model_copy(deep=True)
                version = self.versions[command_id]
            mutate(command)
            with self.lock:
                if command_id not in self.bodies:
                    raise AppException(DeviceErrorCode.COMMAND_NOT_FOUND)
                if self.versions[command_id] != version:
                    continue
                self.bodies[command_id] = command.model_copy(deep=True)
                self.versions[command_id] = version + 1
                if command.is_settled():
                    self.settle_once(command)
                return command
        raise RuntimeError("매번 남이 먼저 썼다")

    def settle_once(self, command: DeviceCommand) -> None:
        if command.id in self.settled_ids:
            return
        self.settled_ids.add(command.id)
        self.open_scores.pop(command.id, None)
        self.receipt_count += 1
        self.settled_queue.append((f"r{self.receipt_count}", command.model_copy(deep=True)))

    def has_newer(self, command: DeviceCommand) -> bool:
        with self.lock:
            target_id = getattr(command, DeviceCommand.TARGET_BY_TYPE[command.command_type])
            latest = self.latest.get((target_id, command.command_type))
            return latest is not None and latest > sort_key(command.created_at, command.id)

    def find_latest(self, *, hub_mac: str, cmd_id: int, for_update: bool = False) -> Optional[DeviceCommand]:
        with self.lock:
            command_id = self.ack_ids.get((self.mac_key(hub_mac), cmd_id))
        return self.find(command_id) if command_id is not None else None

    def find_open(self, *, hub_id: UUID, command_type: CommandType) -> list[DeviceCommand]:
        if DeviceCommand.TARGET_BY_TYPE[command_type] != "hub_id":
            raise ValueError(command_type.value)
        with self.lock:
            ids = self.hub_open.get((hub_id, command_type), set())
            return [self.bodies[i].model_copy(deep=True) for i in ids if not self.bodies[i].is_settled()]

    def find_scheduled_since(self, *, aircon_ids: Sequence[UUID], tick_at: datetime) -> list[DeviceCommand]:
        with self.lock:
            ids = []
            for aircon_id in aircon_ids:
                value = self.ticks.get(aircon_id)
                if value is not None and value.partition("|")[0] >= sort_time(tick_at):
                    ids.append(UUID(value.partition("|")[2]))
        return self.find_many(ids)

    def find_unsent(self, *, created_after: datetime, created_before: datetime) -> list[DeviceCommand]:
        with self.lock:
            low, high = created_after.timestamp(), created_before.timestamp()
            ids = [i for i, score in self.unsent.items() if low <= score < high]
            return [
                self.bodies[i].model_copy(deep=True)
                for i in ids
                if self.bodies[i].status is CommandStatus.PENDING
                and self.bodies[i].source is not CommandSource.AUTO
            ]

    def read_settled(self, *, limit: int) -> list[SettledCommand]:
        with self.lock:
            return [
                SettledCommand(command=c.model_copy(deep=True), receipt=r) for r, c in self.settled_queue
            ][:limit]

    def forget_settled(self, receipts: Sequence[str]) -> None:
        with self.lock:
            self.settled_queue = [(r, c) for r, c in self.settled_queue if r not in set(receipts)]

    def find_overdue(self, *, expired_before: datetime, limit: int) -> list[DeviceCommand]:
        with self.lock:
            ids = [i for i, score in self.open_scores.items() if score < expired_before.timestamp()]
            return [self.bodies[i].model_copy(deep=True) for i in ids][:limit]
