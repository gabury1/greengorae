import logging

from app.core.ports.repository import SensorRepository

logger = logging.getLogger(__name__)


class CreateStoreUsecase:
    def __init__(self, repo: SensorRepository) -> None:
        self.repo = repo

    def execute(self, name: str, store_type: str, address: str = "") -> str:
        store_id = self.repo.create_store(
            name=name,
            store_type=store_type,
            address=address,
        )
        logger.info(
            "매장 생성",
            extra={"_obs": {
                "event": "store_created",
                "log_group": "audit",
                "payload": {
                    "store_id": str(store_id),
                    "store_name": name,
                    "store_type": store_type,
                },
            }},
        )
        return store_id
