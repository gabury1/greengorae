"""메시지 큐(outbound) 포트 정의 — 수신이 넣고 저장 워커가 꺼내는 통로."""

from abc import ABC, abstractmethod

from app.core.ports.contracts.queue_message import QueueMessage


class MessageQueue(ABC):
    # 순수 계약: 몸통은 `...`로 비워 두고 구현은 outbound 어댑터에 위임한다.
    # 큐 하나당 인스턴스 하나다 — 큐 URL 같은 식별자는 어댑터를 만들 때 받고, 메서드는 그것을 모른다.
    # 셋 다 동기다. 수신은 메인 스레드의 flush 루프에서, 저장 워커는 자기 루프에서 부른다.
    @abstractmethod
    def enqueue(self, bodies: list[str]) -> list[int]:
        """본문 여러 건을 넣는다.

        Returns:
            넣지 못한 항목의 `bodies` 안 index 목록. 전부 성공이면 빈 목록이다. 부분 실패를
            예외가 아니라 index 로 돌려주는 것은 호출자가 그 항목만 다시 넣게 하기 위해서다.

        Raises:
            큐 자체에 닿지 못하면(주소 불가, 인증 거부, 타임아웃 등) 하부 클라이언트
            라이브러리가 던지는 예외가 번역 없이 그대로 전파된다.
        """
        ...

    @abstractmethod
    def dequeue(self, max_messages: int, wait_seconds: int) -> list[QueueMessage]:
        """메시지를 최대 `max_messages` 건 꺼낸다. 순서는 약속하지 않는다(standard SQS 는 한 묶음 안에서도
        순서가 바뀐다). 순서가 필요한 쪽은 본문 안의 시각으로 가른다 — 보고는 허브별 최신 승 · 멱등 키.

        꺼낸 메시지는 visibility 동안 다른 `dequeue` 에 보이지 않는다. 그 안에 `complete`
        로 지우지 않으면 다시 보이고, 그때 `received_count` 가 하나 오른다.

        Args:
            max_messages: 한 번에 돌려줄 상한. 큐에 그보다 적으면 있는 만큼만 돌려준다.
            wait_seconds: 비어 있을 때 메시지가 들어오기를 기다리는 최대 초. 0 이면 바로 돌려준다.
                기다릴 수 없는 구현은 이 값을 무시하고 바로 돌려줘도 된다.

        Raises:
            큐 자체에 닿지 못하면 하부 클라이언트 라이브러리가 던지는 예외가 그대로 전파된다.
        """
        ...

    @abstractmethod
    def complete(self, handles: list[str]) -> None:
        """`dequeue` 가 돌려준 handle 의 메시지를 큐에서 지운다. 처리를 마쳤다는 뜻이다.

        이미 지워졌거나 visibility 가 끝나 handle 이 더 유효하지 않은 항목은 조용히 건너뛴다.

        Raises:
            큐 자체에 닿지 못하면 하부 클라이언트 라이브러리가 던지는 예외가 그대로 전파된다.
        """
        ...
