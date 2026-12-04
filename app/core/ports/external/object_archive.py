"""객체 보관소(outbound) 포트 정의. 키에 바이트를 올리고, 다시 읽는다."""

from typing import Protocol


class ObjectArchive(Protocol):
    def put(self, key: str, body: bytes) -> None:
        """`key` 에 `body` 를 올린다. 같은 키가 있으면 덮어쓴다.

        Raises:
            올리지 못하면 구현의 예외가 그대로 올라간다.
        """
        ...

    def get(self, key: str) -> bytes:
        """`key` 의 내용을 읽는다.

        Raises:
            없거나 읽지 못하면 구현의 예외가 그대로 올라간다.
        """
        ...
