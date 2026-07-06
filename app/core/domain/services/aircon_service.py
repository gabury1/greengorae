from decimal import Decimal
from uuid import UUID

from app.common.error import AppException, DashboardErrorCode
from app.core.domain.models.device import Aircon
from app.core.domain.models.composite import AirconWithNodes
from app.core.ports.device_repository import DeviceRepository


class AirconService:
    def __init__(self, repo: DeviceRepository):
        self.repo = repo

    def create(
        self,
        store_id: UUID,
        name: str,
        brand: str,
        protocol: str,
        rated_kw: Decimal,
        model: str | None = None,
        install_location: str | None = None,
    ) -> Aircon:
        if not self.repo.store_exists(store_id):
            raise AppException(DashboardErrorCode.STORE_NOT_FOUND)
        return self.repo.insert_aircon(store_id, name, brand, protocol, rated_kw, model, install_location)

    def update(self, store_id: UUID, aircon_id: UUID, fields: dict) -> Aircon:
        if self.repo.find_aircon(store_id, aircon_id) is None:
            raise AppException(DashboardErrorCode.AIRCON_NOT_FOUND)
        return self.repo.update_aircon(store_id, aircon_id, fields)

    def delete(self, store_id: UUID, aircon_id: UUID) -> None:
        if self.repo.find_aircon(store_id, aircon_id) is None:
            raise AppException(DashboardErrorCode.AIRCON_NOT_FOUND)
        self.repo.delete_aircon(aircon_id)

    def get_detail(self, store_id: UUID, aircon_id: UUID) -> AirconWithNodes | None:
        return self.repo.find_aircon_with_nodes(store_id, aircon_id)

    def list_by_store(self, store_id: UUID) -> list[AirconWithNodes]:
        return self.repo.find_aircons_with_nodes(store_id)
