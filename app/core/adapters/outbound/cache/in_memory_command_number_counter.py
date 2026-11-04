"""프로세스 안에서 `CommandNumberCounter` 를 구현하는 어댑터. 캐시 주소가 없는 로컬 · 개발용이다.

번호를 매기는 프로세스가 앱 하나뿐일 때만 맞다. 앱을 여럿 띄우면 번호가 겹치므로 운영 · 발표에는
캐시 주소(`TEMPIO_CACHE_URL`)를 반드시 두고 `ValkeyCommandNumberCounter` 를 쓴다.
"""

import threading
from typing import Sequence

from app.core.adapters.outbound.cache.valkey_command_number_counter import (
    SEED_GAP,
    LatestCommandNumbers,
    fold,
)
from app.core.ports.external.command_number_counter import CommandNumberCounter


class InMemoryCommandNumberCounter(CommandNumberCounter):
    def __init__(self, seed_source: LatestCommandNumbers):
        self.seed_source = seed_source
        self.values: dict[str, int] = {}
        self.lock = threading.Lock()

    def next(self, *, hub_mac: str) -> int:
        return self.next_many([hub_mac])[0]

    def next_many(self, hub_macs: Sequence[str]) -> list[int]:
        """처음 보는 허브는 DB 최근 번호 + `SEED_GAP` 부터 시작한다. Valkey 어댑터와 같은 규칙이다."""
        with self.lock:
            missing = [mac for mac in dict.fromkeys(hub_macs) if mac not in self.values]
            latest = self.seed_source.latest_cmd_ids(missing) if missing else {}
            for mac in missing:
                self.values[mac] = latest[mac] + SEED_GAP if mac in latest else 0
            numbers = []
            for mac in hub_macs:
                self.values[mac] += 1
                numbers.append(fold(self.values[mac]))
            return numbers
