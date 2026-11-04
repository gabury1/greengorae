"""캐시 키 — 앱 · 제어 워커 · 스케줄러가 같은 키를 봐야 하므로 키는 이 함수들로만 만든다."""

import pytest

from app.core.ports.external.cache_keys import command_number_key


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
