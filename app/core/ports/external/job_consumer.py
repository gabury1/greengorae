"""작업 큐 consumer 포트. 제어 · 스케줄러 · 와치독 워커의 진입점이 각자 이것을 구현한다.

같이 쓰는 것은 「한 바퀴를 돈다」는 약속 하나뿐이다. 어느 큐를 어떤 순서로 꺼내는지, 본문을 무엇으로
읽는지, 실패한 메시지를 어떻게 다루는지는 워커마다 사정이 달라 각자의 구현이 정한다.
바퀴를 몇 번 언제까지 도는지는 각 워커의 `__main__` 이 정한다.
"""

from abc import ABC, abstractmethod


class JobConsumer(ABC):
    @abstractmethod
    async def run_once(self) -> None:
        """한 바퀴를 돈다. 큐에서 꺼내 처리하고, 처리가 끝난 메시지만 지운다.

        Raises:
            큐에 닿지 못하는 등 이 바퀴를 끝내지 못하면 예외. 부르는 쪽은 로그를 남기고 다음 바퀴로 간다.
        """
        ...
