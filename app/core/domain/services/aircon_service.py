from decimal import Decimal
from uuid import UUID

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
        raise NotImplementedError

    def delete(self, store_id: UUID, aircon_id: UUID) -> None:
        raise NotImplementedError

    def get_detail(self, store_id: UUID, aircon_id: UUID) -> AirconWithNodes | None:
        raise NotImplementedError

    def list_by_store(self, store_id: UUID) -> list[AirconWithNodes]:
        raise NotImplementedError
