"""`CommandNumberService` — 허브마다 따로 · 1~65535 를 돈다 · 키가 없으면 DB 최근 번호 + 1,000 부터."""

from __future__ import annotations

from typing import Sequence

from app.core.adapters.outbound.cache.in_memory_cache import InMemoryCache
from app.core.domain.services.device.command_number_service import CommandNumberService
from app.core.ports.external.cache_keys import command_number_key

HUB_A = "9E:1F:00:00:09:01"
HUB_B = "9E:1F:00:00:09:02"


class SeedSource:
    """`DeviceCommandLogRepository.latest_cmd_ids` 대역. 허브마다 DB 에 남은 가장 최근 번호."""

    def __init__(self, latest: dict[str, int] | None = None) -> None:
        self.latest = latest or {}
        self.asked: list[list[str]] = []

    def latest_cmd_ids(self, hub_macs: Sequence[str]) -> dict[str, int]:
        self.asked.append(list(hub_macs))
        return {mac: self.latest[mac] for mac in hub_macs if mac in self.latest}


def _service(seed: SeedSource | None = None) -> CommandNumberService:
    return CommandNumberService(cache=InMemoryCache(), device_command_log_repository=seed or SeedSource())


def test_the_first_number_of_a_fresh_hub_is_one() -> None:
    assert _service().next(hub_mac=HUB_A) == 1


def test_hubs_count_on_their_own() -> None:
    service = _service()
    assert [service.next(hub_mac=HUB_A), service.next(hub_mac=HUB_A), service.next(hub_mac=HUB_B)] == [
        1,
        2,
        1,
    ]


def test_a_lost_counter_starts_well_ahead_of_the_last_stored_number() -> None:
    # 허브는 번호로 옛 명령을 거른다. 번호가 뒤로 가면 그 허브의 새 명령이 전부 버려진다.
    seed = SeedSource({HUB_A: 500})
    service = _service(seed)
    assert [service.next(hub_mac=HUB_A), service.next(hub_mac=HUB_A)] == [1501, 1502]
    # 시드 조회는 키가 없을 때만 돈다.
    assert seed.asked == [[HUB_A]]


def test_after_65535_comes_1() -> None:
    service = _service(SeedSource({HUB_A: 64534}))
    assert [service.next(hub_mac=HUB_A), service.next(hub_mac=HUB_A)] == [65535, 1]


def test_the_key_is_per_hub_mac() -> None:
    cache = InMemoryCache()
    CommandNumberService(cache=cache, device_command_log_repository=SeedSource()).next(hub_mac=HUB_A)
    assert cache.exists(command_number_key(HUB_A)) is True
