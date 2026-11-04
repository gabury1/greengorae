"""캐시(outbound) 포트 정의. 키 하나씩 다룬다."""

from abc import ABC, abstractmethod


class Cache(ABC):
    # 동기다. 값을 잃어도 되는 것만 둔다 — 잃으면 부르는 쪽이 정본(DB)에서 다시 세운다.
    @abstractmethod
    def exists(self, key: str) -> bool:
        """그 키가 있는지 본다."""
        ...

    @abstractmethod
    def set_if_absent(self, key: str, value: int) -> bool:
        """키가 없을 때만 값을 넣는다. 넣었으면 True, 이미 있었으면 아무것도 안 바꾸고 False."""
        ...

    @abstractmethod
    def incr(self, key: str) -> int:
        """키의 정수 값을 1 올리고 올린 값을 준다. 키가 없으면 0 에서 시작한다.

        원자적이다. 여럿이 동시에 불러도 같은 값을 두 번 주지 않는다.
        """
        ...
