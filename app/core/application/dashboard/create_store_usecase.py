import logging

from app.core.adapters.inbound.dto.dashboard_request import CreateStoreRequest
from app.core.adapters.inbound.dto.dashboard_response import StoreCreatedResponse
from app.core.ports.repository import SensorRepository

logger = logging.getLogger(__name__)


class CreateStoreUsecase:
    def __init__(self, repo: SensorRepository) -> None:
        self.repo = repo

    def execute(self, req: CreateStoreRequest) -> StoreCreatedResponse:
        store_id = self.repo.create_store(
            name=req.name,
            store_type=req.store_type,
            address=req.address,
        )
        logger.info(
            "매장 생성",
            extra={"_obs": {
                "event": "store_created",
                "log_group": "audit",
                "payload": {
                    "store_id": str(store_id),
                    "store_name": req.name,
                    "store_type": req.store_type,
                },
            }},
        )
        return StoreCreatedResponse(id=store_id, name=req.name)
