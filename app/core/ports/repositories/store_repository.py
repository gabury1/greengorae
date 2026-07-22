"""StoreRepository 포트 — 매장(stores) 조회 계약.

목적: 매장 테이블을 읽어야 하는 core 코드가 device 저장소를 거치지 않도록,
      매장 조회를 독립 driven 포트로 분리한다.
주요 협력자:
  · 구현체 PostgresStoreRepository (outbound 어댑터).
  · AirconService.create / HubService.register / CreateWorkOrderUsecase —
    매장 선행 존재 검증에 이 포트를 쓴다.
"""

from typing import Protocol
from uuid import UUID


class StoreRepository(Protocol):
    """매장 존재 여부 조회 계약."""

    def store_exists(self, store_id: UUID) -> bool:
        """store_id의 매장이 존재하면 True, 없으면 False.

        매장 엔티티를 로드하지 않고 존재 여부만 판정한다. 없는 매장은 예외가
        아니라 False로 표현하므로, 호출측이 자신의 도메인 에러로 번역한다.
        """
        ...
