"""`Cache` 포트 계약 — 키 하나씩, 증가는 원자적, 없을 때만 넣기.

계약 본문 `CacheContract` 는 진짜 Valkey 통합 테스트(`tests/integration/test_valkey_cache.py`)도
그대로 상속해 돌린다.
"""

from __future__ import annotations

import threading

import pytest

from app.core.adapters.outbound.cache.in_memory_cache import InMemoryCache

KEY = "test:cache:contract"


class CacheContract:
    """하위 클래스가 `cache` 픽스처를 준다. 테스트마다 `KEY` 는 비어 있다."""

    def test_a_missing_key_does_not_exist(self, cache) -> None:
        assert cache.exists(KEY) is False

    def test_incr_starts_a_missing_key_from_zero(self, cache) -> None:
        assert [cache.incr(KEY), cache.incr(KEY)] == [1, 2]
        assert cache.exists(KEY) is True

    def test_set_if_absent_puts_only_the_first_value(self, cache) -> None:
        assert cache.set_if_absent(KEY, 500) is True
        assert cache.set_if_absent(KEY, 900) is False
        assert cache.incr(KEY) == 501

    def test_set_if_absent_leaves_a_counted_key_alone(self, cache) -> None:
        cache.incr(KEY)
        assert cache.set_if_absent(KEY, 500) is False
        assert cache.incr(KEY) == 2

    def test_two_callers_at_once_never_get_the_same_value(self, cache) -> None:
        values: list[int] = []
        lock = threading.Lock()

        def take() -> None:
            for _ in range(50):
                value = cache.incr(KEY)
                with lock:
                    values.append(value)

        threads = [threading.Thread(target=take) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        assert sorted(values) == list(range(1, 201))


class TestInMemoryCache(CacheContract):
    @pytest.fixture()
    def cache(self):
        return InMemoryCache()
