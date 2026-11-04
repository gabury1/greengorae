"""`CommandNumberCounter` 계약 — 허브마다 따로 · 1~65535 를 돈다 · 비면 DB 최근 번호 + 1,000 부터.

계약 본문 `CommandNumberCounterContract` 는 진짜 Valkey 통합 테스트
(`tests/integration/test_valkey_command_number_counter.py`)도 그대로 상속해 돌린다.
"""

from __future__ import annotations

import threading
from typing import Sequence

import pytest

from tests.conftest import FakeCommandNumberCounter

HUB_A = "9E:1F:00:00:09:01"
HUB_B = "9E:1F:00:00:09:02"


class SeedSource:
    """`DeviceCommandRepository.latest_cmd_ids` 대역. 허브마다 DB 에 남은 가장 최근 번호."""

    def __init__(self, latest: dict[str, int] | None = None) -> None:
        self.latest = latest or {}
        self.asked: list[list[str]] = []

    def latest_cmd_ids(self, hub_macs: Sequence[str]) -> dict[str, int]:
        self.asked.append(list(hub_macs))
        return {mac: self.latest[mac] for mac in hub_macs if mac in self.latest}


class CommandNumberCounterContract:
    """하위 클래스가 `make(seed_source)` 픽스처로 카운터를 만든다."""

    def test_the_first_number_of_a_fresh_hub_is_one(self, make) -> None:
        assert make(SeedSource()).next(hub_mac=HUB_A) == 1

    def test_hubs_count_on_their_own(self, make) -> None:
        counter = make(SeedSource())
        assert [counter.next(hub_mac=HUB_A), counter.next(hub_mac=HUB_A), counter.next(hub_mac=HUB_B)] == [
            1,
            2,
            1,
        ]

    def test_a_lost_counter_starts_well_ahead_of_the_last_stored_number(self, make) -> None:
        # 허브는 번호로 옛 명령을 거른다. 번호가 뒤로 가면 그 허브의 새 명령이 전부 버려진다.
        seed = SeedSource({HUB_A: 500})
        counter = make(seed)
        assert counter.next(hub_mac=HUB_A) == 1501
        assert counter.next(hub_mac=HUB_A) == 1502
        # 시드 조회는 키가 없을 때만 돈다.
        assert seed.asked == [[HUB_A]]

    def test_after_65535_comes_1(self, make) -> None:
        counter = make(SeedSource({HUB_A: 64534}))
        assert [counter.next(hub_mac=HUB_A), counter.next(hub_mac=HUB_A)] == [65535, 1]

    def test_next_many_gives_each_slot_a_number_in_order(self, make) -> None:
        counter = make(SeedSource())
        assert counter.next_many([HUB_A, HUB_B, HUB_A, HUB_A]) == [1, 1, 2, 3]
        assert counter.next(hub_mac=HUB_A) == 4

    def test_next_many_of_nothing_is_nothing(self, make) -> None:
        assert make(SeedSource()).next_many([]) == []

    def test_two_callers_at_once_never_get_the_same_number(self, make) -> None:
        counter = make(SeedSource())
        numbers: list[int] = []
        lock = threading.Lock()

        def take() -> None:
            for _ in range(50):
                number = counter.next(hub_mac=HUB_A)
                with lock:
                    numbers.append(number)

        threads = [threading.Thread(target=take) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        assert sorted(numbers) == list(range(1, 201))


class TestFakeCommandNumberCounter(CommandNumberCounterContract):
    @pytest.fixture()
    def make(self):
        return lambda seed_source: FakeCommandNumberCounter(seed_source)
