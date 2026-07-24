"""허브·노드·에어컨 영속화를 위한 저장소 포트(계약)."""

from decimal import Decimal
from typing import Optional, Protocol, runtime_checkable
from uuid import UUID

from app.core.domain.models.device.aircon import Aircon
from app.core.domain.models.device.enums.device_status import DeviceStatus
from app.core.domain.models.device.hub import Hub
from app.core.domain.models.device.node import Node
from app.core.ports.read_models.composite import AirconWithNodesView, HubWithNodesView


# runtime_checkable: 구조적 타이핑(덕 타이핑)이라 어댑터가 명시적 상속 없이도
# 이 계약을 만족하는지 isinstance로 런타임 검증 가능 — DI 배선 시 계약 위반 조기 발견용.
@runtime_checkable
class DeviceRepository(Protocol):
    # status: 도메인이 결정한 상태 전이(수신 = ONLINE)를 저장소가 반영만 하도록 넘겨받는다.
    def upsert_hub(
        self,
        mac_address: str,
        name: str,
        firmware_version: str,
        status: DeviceStatus,
    ) -> Hub: ...

    def upsert_node(
        self,
        hub_id: UUID,
        mac_address: str,
        node_type: str,
        firmware_version: str,
        status: DeviceStatus,
    ) -> Node: ...

    def insert_aircon(
        self,
        store_id: UUID,
        name: str,
        brand: str,
        protocol: str,
        rated_kw: Decimal,
        model: Optional[str] = None,
        install_location: Optional[str] = None,
    ) -> Aircon: ...

    def update_aircon(self, store_id: UUID, aircon_id: UUID, fields: dict) -> Aircon: ...

    def delete_aircon(self, aircon_id: UUID) -> bool: ...

    # store_id를 함께 받는 find_aircon: 테넌트(매장) 경계 안에서만 조회 → 타 매장 자원 접근 차단.
    def find_aircon(self, store_id: UUID, aircon_id: UUID) -> Optional[Aircon]: ...

    # find_aircon_by_id: 매장 경계 없이 전역 조회 — 내부 시스템 경로(노드→에어컨 역참조 등)용.
    def find_aircon_by_id(self, aircon_id: UUID) -> Optional[Aircon]: ...

    def find_aircons_with_nodes(self, store_id: UUID) -> list[AirconWithNodesView]: ...

    def find_aircon_with_nodes(
        self,
        store_id: UUID,
        aircon_id: UUID,
    ) -> Optional[AirconWithNodesView]: ...

    def find_node(self, node_id: UUID) -> Optional[Node]: ...

    def find_node_by_aircon_and_type(
        self,
        aircon_id: UUID,
        node_type: str,
    ) -> Optional[Node]: ...

    # aircon_id=None 허용: 노드를 에어컨에서 '해제'(매핑 끊기)하는 의미까지 한 시그니처에 포함.
    def update_node_aircon(self, node_id: UUID, aircon_id: Optional[UUID]) -> None: ...

    # 반환 int = 영향받은 노드 수. 삭제·해제된 행 개수를 호출측이 감사/로그에 쓸 수 있게.
    def clear_nodes_by_aircon(self, aircon_id: UUID) -> int: ...

    def find_unassigned_nodes(self, store_id: UUID) -> list[Node]: ...

    def find_hub(self, store_id: UUID, hub_id: UUID) -> Optional[Hub]: ...

    # MAC로 조회: 허브가 스스로 등록/부팅할 때 아직 store에 안 묶인 상태를 식별하는 진입점.
    def find_hub_by_mac(self, mac_address: str) -> Optional[Hub]: ...

    def find_hub_by_id(self, hub_id: UUID) -> Optional[Hub]: ...

    def find_hubs_by_store(self, store_id: UUID) -> list[Hub]: ...

    def find_hub_with_nodes(
        self,
        store_id: UUID,
        hub_id: UUID,
    ) -> Optional[HubWithNodesView]: ...

    # store_id=None 허용: 허브를 매장에서 떼어내는 '등록 해제' 케이스 포함.
    def update_hub_store(self, hub_id: UUID, store_id: Optional[UUID]) -> None: ...

    def update_hub_name(self, hub_id: UUID, name: str) -> None: ...

    # 매장 미배정 허브 목록 — 프로비저닝 UI에서 "붙일 수 있는 허브" 후보 제공용.
    def find_unregistered_hubs(self) -> list[Hub]: ...

    def clear_nodes_aircon_by_hub(self, hub_id: UUID) -> int: ...
