"""Valkey 로 `CommandNumberCounter` 포트를 구현하는 어댑터. 허브 MAC 마다 키 하나를 올린다.

운영 · 발표는 ElastiCache 서버리스(Valkey 엔진, TLS `rediss://`), 로컬 · CI 는 compose 의 valkey 다.
"""

from typing import Protocol, Sequence

import valkey

from app.core.domain.models.device.device_command import CMD_ID_MAX
from app.core.ports.external.command_number_counter import CommandNumberCounter

# 카운터를 잃었을 때 DB 의 최근 번호보다 이만큼 앞에서 다시 시작한다. 잃기 직전에 매겼지만 아직
# DB 에 안 들어간 번호를 넘어서려는 여유다.
SEED_GAP = 1000
KEY_PREFIX = "cmd_id:"


class LatestCommandNumbers(Protocol):
    """시드를 읽는 곳. `DeviceCommandRepository.latest_cmd_ids` 가 이 모양이다."""

    def latest_cmd_ids(self, hub_macs: Sequence[str]) -> dict[str, int]: ...


class ValkeyCommandNumberCounter(CommandNumberCounter):
    def __init__(self, client: valkey.Valkey, seed_source: LatestCommandNumbers):
        self.client = client
        self.seed_source = seed_source

    @classmethod
    def from_url(cls, url: str, seed_source: LatestCommandNumbers) -> "ValkeyCommandNumberCounter":
        return cls(valkey.Valkey.from_url(url), seed_source)

    def next(self, *, hub_mac: str) -> int:
        return self.next_many([hub_mac])[0]

    def next_many(self, hub_macs: Sequence[str]) -> list[int]:
        """허브마다 `INCRBY 키 개수` 를 파이프라인 한 번으로 보내고, 끝값에서 거슬러 번호를 만든다.

        키가 없는 허브는 먼저 DB 최근 번호 + `SEED_GAP` 을 `SET NX` 로 넣는다. 둘이 동시에 넣어도
        먼저 넣은 값 하나만 남는다.
        """
        if not hub_macs:
            return []
        counts: dict[str, int] = {}
        for mac in hub_macs:
            counts[mac] = counts.get(mac, 0) + 1
        self.seed_missing(list(counts))

        pipeline = self.client.pipeline(transaction=False)
        for mac, count in counts.items():
            pipeline.incrby(KEY_PREFIX + mac, count)
        ends = dict(zip(counts, pipeline.execute()))

        # 허브마다 받은 구간의 첫 값부터 차례로 나눠 준다.
        cursors = {mac: ends[mac] - counts[mac] + 1 for mac in counts}
        numbers = []
        for mac in hub_macs:
            numbers.append(fold(cursors[mac]))
            cursors[mac] += 1
        return numbers

    def seed_missing(self, hub_macs: list[str]) -> None:
        """키가 없는 허브만 시드를 넣는다. 시드 조회는 그때만 돈다."""
        exists = self.client.pipeline(transaction=False)
        for mac in hub_macs:
            exists.exists(KEY_PREFIX + mac)
        missing = [mac for mac, found in zip(hub_macs, exists.execute()) if not found]
        if not missing:
            return
        latest = self.seed_source.latest_cmd_ids(missing)
        seeding = self.client.pipeline(transaction=False)
        for mac in missing:
            start = latest[mac] + SEED_GAP if mac in latest else 0
            seeding.set(KEY_PREFIX + mac, start, nx=True)
        seeding.execute()


def fold(counter_value: int) -> int:
    """카운터 값을 1~`CMD_ID_MAX` 로 접는다. 0 은 나오지 않는다."""
    return (counter_value - 1) % CMD_ID_MAX + 1
