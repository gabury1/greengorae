"""프로세스 안에서 `Cache` 포트를 구현하는 어댑터. 캐시 주소가 없는 로컬 · 개발 · 테스트용이다.

값을 프로세스 하나만 본다. 앱을 여럿 띄우면 서로의 값을 모르므로 운영 · 발표에는 캐시 주소
(`TEMPIO_CACHE_URL`)를 반드시 두고 `ValkeyCache` 를 쓴다.
"""

import threading

from app.core.ports.external.cache import Cache


class InMemoryCache(Cache):
    def __init__(self) -> None:
        self.values: dict[str, int] = {}
        self.lock = threading.Lock()

    def exists(self, key: str) -> bool:
        with self.lock:
            return key in self.values

    def set_if_absent(self, key: str, value: int) -> bool:
        with self.lock:
            if key in self.values:
                return False
            self.values[key] = value
            return True

    def incr(self, key: str) -> int:
        with self.lock:
            self.values[key] = self.values.get(key, 0) + 1
            return self.values[key]
