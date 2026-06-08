from abc import ABC, abstractmethod
from decimal import Decimal
from typing import Optional
from uuid import UUID

from app.core.domain.models.device import Aircon, Hub, Node
from app.core.domain.models.composite import AirconWithNodes, HubWithNodes


class DeviceRepository(ABC):
    @abstractmethod
    def upsert_hub(self, mac_address: str, name: str, firmware_version: str) -> Hub: ...

    @abstractmethod
    def upsert_node(self, hub_id: UUID, mac_address: str, node_type: str, firmware_version: str) -> Node: ...

    @abstractmethod
    def insert_aircon(self, store_id: UUID, name: str, brand: str, protocol: str, rated_kw: Decimal, model: Optional[str] = None, install_location: Optional[str] = None) -> Aircon: ...

    @abstractmethod
    def delete_aircon(self, aircon_id: UUID) -> bool: ...

    @abstractmethod
    def find_aircon(self, store_id: UUID, aircon_id: UUID) -> Optional[Aircon]: ...

    @abstractmethod
    def find_aircon_by_id(self, aircon_id: UUID) -> Optional[Aircon]: ...

    @abstractmethod
    def find_aircons_with_nodes(self, store_id: UUID) -> list[AirconWithNodes]: ...

    @abstractmethod
    def find_aircon_with_nodes(self, store_id: UUID, aircon_id: UUID) -> Optional[AirconWithNodes]: ...

    @abstractmethod
    def find_node(self, node_id: UUID) -> Optional[Node]: ...

    @abstractmethod
    def find_node_by_aircon_and_type(self, aircon_id: UUID, node_type: str) -> Optional[Node]: ...

    @abstractmethod
    def update_node_aircon(self, node_id: UUID, aircon_id: Optional[UUID]) -> None: ...

    @abstractmethod
    def clear_nodes_by_aircon(self, aircon_id: UUID) -> int: ...

    @abstractmethod
    def find_unassigned_nodes(self, store_id: UUID) -> list[Node]: ...

    @abstractmethod
    def find_hub(self, store_id: UUID, hub_id: UUID) -> Optional[Hub]: ...

    @abstractmethod
    def find_hub_by_mac(self, mac_address: str) -> Optional[Hub]: ...

    @abstractmethod
    def find_hubs_by_store(self, store_id: UUID) -> list[Hub]: ...

    @abstractmethod
    def find_hub_with_nodes(self, store_id: UUID, hub_id: UUID) -> Optional[HubWithNodes]: ...

    @abstractmethod
    def update_hub_store(self, hub_id: UUID, store_id: Optional[UUID]) -> None: ...

    @abstractmethod
    def update_hub_name(self, hub_id: UUID, name: str) -> None: ...

    @abstractmethod
    def find_unregistered_hubs(self) -> list[Hub]: ...

    @abstractmethod
    def clear_nodes_aircon_by_hub(self, hub_id: UUID) -> int: ...

    @abstractmethod
    def store_exists(self, store_id: UUID) -> bool: ...
