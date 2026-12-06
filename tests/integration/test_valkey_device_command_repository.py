"""`ValkeyDeviceCommandRepository` 가 진짜 Valkey 에서 진행 중 명령 계약을 지키는지 잰다.

계약 본문은 tests/unit/test_device_command_cache_contract.py 의 `DeviceCommandCacheContract` 그대로다.
접속은 `TEMPIO_TEST_CACHE_URL`(로컬 compose 는 redis://localhost:6379/0). 없으면 skip,
`TEMPIO_REQUIRE_CACHE=1` 이면 대신 실패한다. 테스트 전용 Valkey 라 테스트마다 `gg:` 로 시작하는 키만 지운다.
"""

import os

import pytest
import valkey

from app.core.adapters.outbound.cache.valkey_device_command_repository import ValkeyDeviceCommandRepository
from tests.unit.test_device_command_cache_contract import STORE_TTL_SECONDS, DeviceCommandCacheContract

URL_ENV = "TEMPIO_TEST_CACHE_URL"
REQUIRE_ENV = "TEMPIO_REQUIRE_CACHE"


def _url() -> str:
    url = os.environ.get(URL_ENV, "")
    if url:
        return url
    reason = f"{URL_ENV} 가 없어 Valkey 명령 저장소 테스트를 건너뛴다"
    if os.environ.get(REQUIRE_ENV) == "1":
        raise RuntimeError(f"{REQUIRE_ENV}=1 — {reason}")
    pytest.skip(reason)


def _clear(client: valkey.Valkey) -> None:
    for key in client.scan_iter(match="gg:*"):
        client.delete(key)


class TestValkeyDeviceCommandRepository(DeviceCommandCacheContract):
    @pytest.fixture()
    def repo(self):
        client = valkey.Valkey.from_url(_url())
        _clear(client)
        yield ValkeyDeviceCommandRepository(client, command_ttl_seconds=STORE_TTL_SECONDS)
        _clear(client)
        client.close()
