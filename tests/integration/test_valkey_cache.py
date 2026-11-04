"""`ValkeyCache` 가 진짜 Valkey 에서 캐시 계약을 지키는지 잰다.

계약 본문은 tests/unit/test_cache_contract.py 의 `CacheContract` 그대로다.
접속은 `TEMPIO_TEST_CACHE_URL`(로컬 compose 는 redis://localhost:6379/0). 없으면 skip,
`TEMPIO_REQUIRE_CACHE=1` 이면 대신 실패한다. 테스트마다 자기 키만 지운다.
"""

import os

import pytest
import valkey

from app.core.adapters.outbound.cache.valkey_cache import ValkeyCache
from tests.unit.test_cache_contract import KEY, CacheContract

URL_ENV = "TEMPIO_TEST_CACHE_URL"
REQUIRE_ENV = "TEMPIO_REQUIRE_CACHE"


def _url() -> str:
    url = os.environ.get(URL_ENV, "")
    if url:
        return url
    reason = f"{URL_ENV} 가 없어 Valkey 캐시 테스트를 건너뛴다"
    if os.environ.get(REQUIRE_ENV) == "1":
        raise RuntimeError(f"{REQUIRE_ENV}=1 — {reason}")
    pytest.skip(reason)


class TestValkeyCache(CacheContract):
    @pytest.fixture()
    def cache(self):
        client = valkey.Valkey.from_url(_url())
        client.delete(KEY)
        yield ValkeyCache(client)
        client.delete(KEY)
        client.close()
