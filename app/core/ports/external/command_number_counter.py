"""명령 번호 카운터(outbound) 포트 정의. 허브로 나갈 명령 번호를 허브마다 따로 매긴다."""

from abc import ABC, abstractmethod
from typing import Sequence


class CommandNumberCounter(ABC):
    # 번호는 1 부터 `CMD_ID_MAX`(65535) 까지 돌고 0 은 쓰지 않는다. 열쇠는 허브 MAC 이다.
    # 동기다. 번호는 명령 행을 넣는 트랜잭션에 들어가기 전에 받는다.
    #
    # 매긴 번호는 돌려놓지 않는다. 받고 나서 행을 못 넣었으면 그 번호는 비지만, 허브는 빈 번호를
    # 신경 쓰지 않는다. 번호는 뒤로 가지 않는다. 카운터를 잃으면 DB 의 최근 번호보다 앞에서 다시
    # 시작한다(허브가 번호로 옛 명령을 거르기 때문이다).
    @abstractmethod
    def next(self, *, hub_mac: str) -> int:
        """그 허브의 다음 번호 하나를 준다."""
        ...

    @abstractmethod
    def next_many(self, hub_macs: Sequence[str]) -> list[int]:
        """허브 MAC 목록의 자리마다 번호 하나씩을 준다. 같은 허브가 여러 번 나오면 연속 번호다.

        버킷 하나가 여러 허브의 명령을 한 번에 기록할 때 쓴다. 돌려주는 목록은 `hub_macs` 와
        같은 순서 · 같은 길이다.
        """
        ...
