"""작업 큐(outbound) 포트 정의. 워커에게 시킬 일을 넘기는 창구는 이것 하나다."""

from abc import ABC, abstractmethod

from app.core.ports.contracts.queue_job import QueueJob


class JobQueue(ABC):
    # 앱 · 스케줄러 · 와치독이 워커에게 일을 넘길 때 모두 이 포트를 쓴다. 넣을 큐는 작업의 `queue_name` 이 정한다.
    # async 인 까닭: 부르는 유스케이스가 전부 async 이고, 같은 프로세스 구현은 핸들러를 바로 await 한다.
    # 꺼내는 쪽(워커)은 이 포트를 거치지 않고 `MessageQueue` 를 직접 쥔다.
    @abstractmethod
    async def enqueue(self, job: QueueJob) -> None:
        """작업 한 건을 그 작업의 큐에 넣는다. 기록을 커밋한 뒤에 부른다.

        Raises:
            큐가 받지 않거나 그 `queue_name` 의 큐가 없으면 예외. 기록은 이미 있으므로 부르는 쪽은
            「접수됨」으로 답할 수 있다. 안 나간 명령은 와치독이 다시 넣는다.
        """
        ...
