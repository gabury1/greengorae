"""Valkey 로 `Cache` 포트를 구현하는 어댑터.

운영 · 발표는 ElastiCache 서버리스(Valkey 엔진, TLS `rediss://`), 로컬 · CI 는 compose 의 valkey 다.
"""

import valkey

from app.core.ports.external.cache import Cache


class ValkeyCache(Cache):
    def __init__(self, client: valkey.Valkey):
        self.client = client

    @classmethod
    def from_url(cls, url: str) -> "ValkeyCache":
        return cls(valkey.Valkey.from_url(url))

    def exists(self, key: str) -> bool:
        return bool(self.client.exists(key))

    def set_if_absent(self, key: str, value: int) -> bool:
        return bool(self.client.set(key, value, nx=True))

    def incr(self, key: str) -> int:
        return int(self.client.incr(key))
