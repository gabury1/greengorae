"""장치 조회 포트(질의 계약) — 엔티티 하나로 답할 수 없는 투영만 진다.

정본 포트(`ports.repositories.{aircon,hub,node}_repository`)가 엔티티를
주고받는 자리라면, 여기는 부모+자식을 한 덩이로 내는 조인 투영이 온다
(에어컨+노드, 허브+노드).

- 구현체는 PostgresDeviceQueries(outbound 어댑터) — 정본 구현(PostgresAirconRepository·
  PostgresHubRepository·PostgresNodeRepository)과 파일이 갈려 있다(import-linter
  독립성 계약이 파일 단위라 서로 import 하지 않는다).
- 반환 read model은 app.core.ports.contracts.composite에 있다.
"""

from typing import Optional, Protocol, runtime_checkable
from uuid import UUID

from app.core.ports.contracts.composite import AirconWithNodesView, HubWithNodesView


# runtime_checkable: 구조적 타이핑(덕 타이핑)이라 어댑터가 명시적 상속 없이도
# 이 계약을 만족하는지 isinstance로 런타임 검증 가능 — DI 배선 시 계약 위반 조기 발견용.
@runtime_checkable
class DeviceQueries(Protocol):
    def find_aircons_with_nodes(self, store_id: UUID) -> list[AirconWithNodesView]: ...

    def find_aircon_with_nodes(
        self,
        store_id: UUID,
        aircon_id: UUID,
    ) -> Optional[AirconWithNodesView]: ...

    def find_hub_with_nodes(
        self,
        store_id: UUID,
        hub_id: UUID,
    ) -> Optional[HubWithNodesView]: ...
