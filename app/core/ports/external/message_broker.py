"""명령 발행(outbound) 포트 정의.

목적: 애플리케이션 유스케이스가 에어컨 제어 명령을 외부 메시지 브로커로 내보낼 때
의존할 추상 계약을 제공한다. 여기엔 "어떻게" 보내는지(MQTT 토픽·QoS·재연결)는 없고
"무엇을 할 수 있는가"만 있다.

핵심 책임:
- connect/disconnect: 브로커 세션 수명주기 계약.
- publish_commands: CommandEnvelope 한 건을 발행하는 계약.

주요 협력자:
- app.core.ports.contracts.command.CommandEnvelope — 발행 페이로드 값객체(포트 계약의 입력 타입).
- 이 ABC의 실제 구현체는 outbound 어댑터(MQTT 등)가 담당한다.
"""

from abc import ABC, abstractmethod

from app.core.ports.contracts.command import CommandEnvelope


class CommandPublisher(ABC):
    # 순수 계약: 몸통은 `...`로 비워 두고 구현은 outbound 어댑터에 위임한다.
    # 브로커 종류(MQTT/AMQP 등)를 갈아끼워도 도메인/유스케이스는 이 인터페이스만 알면 된다.
    @abstractmethod
    async def connect(self) -> None: ...

    @abstractmethod
    async def disconnect(self) -> None: ...

    @abstractmethod
    async def publish_commands(self, envelope: CommandEnvelope) -> None: ...
