# ══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Ports · 계약   [폴더: ports]
# 왜 이 레이어인가: 도메인/애플리케이션이 "명령을 바깥으로 발행"하려고 필요로 하는
#   아웃바운드 계약(CommandPublisher)을 ABC로 '정의'만 한다. connect/disconnect/
#   publish_commands 시그니처만 있고 구현 몸통(`...`)은 없다 — 실제 MQTT/브로커 연결은
#   outbound 어댑터가 이 계약을 상속해 채운다. 인터페이스만 있으니 의존성 역전의 축.
# 의존 규칙: ports는 순수 계약 — 도메인/포트 내부만 참조하고, 어댑터·인프라(paho, fastapi,
#   sqlalchemy 등)나 애플리케이션은 절대 import 안 함. 화살표는 안(도메인)만 바라본다.
# 경계 점검: ✅ import는 abc(표준)와 app.core.ports.models(CommandEnvelope) 뿐. 인프라·
#   프레임워크·구체 어댑터를 하나도 끌어오지 않아 순수 계약 규칙을 지킨다.
# ═══════════════════════════════════════════════════════
"""명령 발행(outbound) 포트 정의.

목적: 애플리케이션 유스케이스가 에어컨 제어 명령을 외부 메시지 브로커로 내보낼 때
의존할 추상 계약을 제공한다. 여기엔 "어떻게" 보내는지(MQTT 토픽·QoS·재연결)는 없고
"무엇을 할 수 있는가"만 있다.

핵심 책임:
- connect/disconnect: 브로커 세션 수명주기 계약.
- publish_commands: CommandEnvelope 한 건을 발행하는 계약.

주요 협력자:
- app.core.ports.models.CommandEnvelope — 발행 페이로드 값객체(포트 계약의 입력 타입).
- 이 ABC의 실제 구현체는 outbound 어댑터(MQTT 등)가 담당한다.
"""

from abc import ABC, abstractmethod

from app.core.ports.models import CommandEnvelope


class CommandPublisher(ABC):
    # 순수 계약: 몸통은 `...`로 비워 두고 구현은 outbound 어댑터에 위임한다.
    # 브로커 종류(MQTT/AMQP 등)를 갈아끼워도 도메인/유스케이스는 이 인터페이스만 알면 된다.
    @abstractmethod
    async def connect(self) -> None: ...

    @abstractmethod
    async def disconnect(self) -> None: ...

    @abstractmethod
    async def publish_commands(self, envelope: CommandEnvelope) -> None: ...
