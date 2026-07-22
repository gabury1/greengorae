"""매장 생성 유스케이스.

목적: 대시보드에서 들어온 매장 생성 요청을 받아 신규 매장을 등록한다.
핵심책임:
  - 원시 입력(name·store_type·address)을 StoreRepository.create_store 호출로 변환(조율).
  - 생성 사실을 감사(audit) 로그 그룹에 구조화 로그로 남김.
  - 생성된 store_id를 반환.
주요 협력자:
  - 포트: StoreRepository (저장 위임 — 구체 DB 어댑터를 모름).
"""

import logging

from app.core.ports.repositories.store_repository import StoreRepository

logger = logging.getLogger(__name__)


class CreateStoreUsecase:
    def __init__(self, store_repository: StoreRepository) -> None:
        # 구체 DB 클래스가 아니라 포트 타입을 받는다 → 의존성 역전 유지.
        self.store_repository = store_repository

    def execute(self, name: str, store_type: str, address: str = "") -> str:
        """매장을 저장소에 등록하고 감사 로그를 남긴 뒤 생성된 store_id를 반환."""
        store_id = self.store_repository.create_store(
            name=name,
            store_type=store_type,
            address=address,
        )
        # audit 로그 그룹으로 분류 — 매장 생성은 되돌릴 수 없는 관리 이벤트라
        # 추적 가능해야 함. _obs 규약은 로그 파이프라인(Loki)이 집계에 사용.
        logger.info(
            "매장 생성",
            extra={
                "_obs": {
                    "event": "store_created",
                    "log_group": "audit",
                    "payload": {
                        "store_id": str(store_id),
                        "store_name": name,
                        "store_type": store_type,
                    },
                }
            },
        )
        return store_id
