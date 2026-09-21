"""명령 발행(outbound) 포트 정의.

목적: 애플리케이션 유스케이스가 에어컨 제어 명령을 외부 메시지 브로커로 내보낼 때
의존할 추상 계약을 제공한다. 여기엔 "어떻게" 보내는지(MQTT 토픽·QoS·재연결)는 없고
"무엇을 할 수 있는가"만 있다.

핵심 책임:
- connect/disconnect: 브로커 세션 수명주기 계약.
- publish_commands: CommandEnvelope 한 건을 발행하는 계약.
- publish_hub_whitelist(`HubWhitelistPublisher`): 화이트리스트 Replace 메시지 한 건을
  발행하는 계약(허브 화이트리스트 설계 §6).

주요 협력자:
- app.core.ports.contracts.command.CommandEnvelope — 발행 페이로드 값객체(포트 계약의 입력 타입).
- app.core.ports.contracts.hub_whitelist.WhitelistReplaceMessage — 화이트리스트 발행 페이로드.
- 이 ABC의 실제 구현체는 outbound 어댑터(MQTT 등)가 담당한다.
"""

from abc import ABC, abstractmethod
from typing import Protocol, runtime_checkable

from app.core.ports.contracts.command import CommandEnvelope
from app.core.ports.contracts.hub_whitelist import WhitelistReplaceMessage


class CommandPublisher(ABC):
    # 순수 계약: 몸통은 `...`로 비워 두고 구현은 outbound 어댑터에 위임한다.
    # 브로커 종류(MQTT/AMQP 등)를 갈아끼워도 도메인/유스케이스는 이 인터페이스만 알면 된다.
    @abstractmethod
    async def connect(self) -> None:
        """브로커 세션을 연다.

        Raises:
            브로커 연결에 실패하면(주소 불가, 인증 거부, 타임아웃 등) 하부 클라이언트
            라이브러리가 던지는 예외가 번역 없이 그대로 전파된다.
        """
        ...

    @abstractmethod
    async def disconnect(self) -> None:
        """브로커 세션을 닫는다. 이미 연결이 없으면 아무 것도 하지 않는다(예외 없음).

        Raises:
            연결이 있는 상태에서 종료 처리 자체가 실패하면(예: 소켓 정리 실패) 하부
            클라이언트 라이브러리가 던지는 예외가 번역 없이 그대로 전파될 수 있다.
        """
        ...

    @abstractmethod
    async def publish_commands(self, envelope: CommandEnvelope) -> None:
        """envelope 한 건(허브 하나 + 명령 목록)을 발행한다.

        Raises:
            AppException(InfraErrorCode.MQTT_NOT_CONNECTED): 연결이 끊긴 상태에서
                자가 재연결까지 실패하면.
            이미 연결된 상태에서 발행이 실패하면 재연결 후 1회만 재시도한다. 그 재시도까지
            실패하면 AppException으로 번역되지 않고, 하부 클라이언트가 던진 원래 예외
            (예: 타임아웃, 프로토콜 오류)가 그대로 전파된다.
        """
        ...


# runtime_checkable: `CommandPublisher` 는 명령 발행이라는 기존 계약이고, 화이트리스트
# 발행은 **다른 창구**다(허브 화이트리스트 설계 §6) — 기존 ABC 에 추상 메서드를 더하면
# 그 ABC 를 이미 구현한 자리(실제 MQTT 어댑터) 전부가 즉시 미구현으로 깨진다. 그래서
# 새 계약을 별도 Protocol 로 열었다. 실제 발행자 `MqttPublisher`
# (`adapters/outbound/messaging/mqtt_publisher.py`)는 **명시 상속**으로 두 계약
# (`CommandPublisher`·`HubWhitelistPublisher`)을 동시에 만족한다 — `Protocol` 이 구조적
# 타이핑을 지원해도, 실제로 두 Protocol 을 한 클래스 선언에 나란히 상속해 "이 클래스가
# 이 계약들을 만족하려고 한다"는 의도를 명시적으로 남기는 쪽을 이 레포는 선호한다.
@runtime_checkable
class HubWhitelistPublisher(Protocol):
    async def publish_hub_whitelist(self, *, hub_mac: str, message: WhitelistReplaceMessage) -> None:
        """화이트리스트 Replace 메시지 한 건을 그 허브에 발행한다.

        `commands` 발행과 **같은 토픽**(`tempio/{콜론 없는 소문자 hub_mac}/commands`)을
        쓰지만 **다른 메시지**다 — 계약이 "`commands` 와 `whitelist` 가 한 메시지에
        같이 있으면 전체가 거절된다"고 못박아서다(설계 §2.1). 그래서 이 메서드는
        `CommandEnvelope` 를 안 받고 `WhitelistReplaceMessage` 하나만 받는다 — 호출자가
        실수로 둘을 한 봉투에 담을 길 자체를 타입으로 막는다.

        Raises:
            `publish_commands` 와 같은 재연결·재시도 계약을 따른다(구현은 그 본체를
            공유한다 — 설계 §8.1). 재시도까지 실패하면 하부 클라이언트 예외가 그대로
            전파되고, 그 예외를 삼켜 `published=False` 로 접는 것은 이 포트가 아니라
            호출부(`HubWhitelistPublishService`)의 몫이다(§3 D12).
        """
        ...
