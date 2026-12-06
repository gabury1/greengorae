"""캐시 키 — 앱 · 제어 워커 · 스케줄러가 같은 키를 봐야 하므로 키는 이 함수들로만 만든다."""

import pytest

from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from app.core.ports.external.cache_keys import (
    SHARD_COUNT,
    ack_key,
    command_key,
    command_number_key,
    open_set_key,
    settled_stream_key,
    shard_of,
    sort_key,
)


def test_the_command_number_key_is_the_service_prefix_and_the_compact_mac() -> None:
    # 키 모양이 바뀌면 배포 중에 옛 프로세스와 새 프로세스가 카운터를 따로 쥔다. 바꿀 때는 이 테스트를 같이 고친다.
    assert command_number_key("AA:BB:CC:DD:EE:01") == "gg:cmd_id:aabbccddee01"


@pytest.mark.parametrize("written", ["aa:bb:cc:dd:ee:01", "AABBCCDDEE01", "aabbccddee01"])
def test_every_way_of_writing_one_hub_gives_one_key(written: str) -> None:
    assert command_number_key(written) == command_number_key("AA:BB:CC:DD:EE:01")


def test_each_hub_has_its_own_command_number_key() -> None:
    assert command_number_key("AA:BB:CC:DD:EE:01") != command_number_key("AA:BB:CC:DD:EE:02")


def test_a_value_that_is_not_a_mac_makes_no_key() -> None:
    with pytest.raises(ValueError):
        command_number_key("hello")


def test_a_command_key_carries_its_shard_in_braces() -> None:
    command_id = UUID("01938a52-0000-7000-8000-000000000001")
    shard = shard_of(command_id)

    assert command_key(command_id) == f"gg:{{{shard}}}:cmd:{command_id}"
    assert settled_stream_key(shard) == f"gg:{{{shard}}}:settled"
    assert open_set_key(shard) == f"gg:{{{shard}}}:open"


def test_every_command_lands_in_one_of_the_fixed_shards() -> None:
    names = {shard_of(uuid4()) for _ in range(500)}

    assert names <= {f"s{index:02d}" for index in range(SHARD_COUNT)}
    assert len(names) == SHARD_COUNT


def test_the_ack_key_folds_the_mac() -> None:
    assert ack_key("AA:BB:CC:DD:EE:01", 7) == "gg:ack:aabbccddee01:7"


def test_sort_keys_compare_as_time_then_id_whatever_the_zone() -> None:
    kst = timezone(timedelta(hours=9))
    low, high = UUID(int=1), UUID(int=2)
    early = datetime(2026, 12, 6, 9, 0, 0, 5, tzinfo=timezone.utc)
    same_instant = early.astimezone(kst)
    later = early + timedelta(microseconds=1)

    assert sort_key(early, low) == sort_key(same_instant, low)
    assert sort_key(early, low) < sort_key(early, high) < sort_key(later, low)
    assert sort_key(early, low).startswith("20261206T090000.000005|")
