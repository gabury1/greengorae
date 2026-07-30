"""StoreQueries 포트 — 매장(stores) 도메인의 조회(투영) 계약.

목적: 엔티티 하나로 답할 수 없는 것(여러 엔티티를 조인한 투영·집계·화면 전용 조립)을
      정본 포트(StoreRepository)에서 떼어내, 조회 전용 계약으로 따로 세운다.
      정본이 엔티티를 주고받는 자리이므로, 저장소가 View 조립소가 되지 않도록 자리를 가른다.
주요 협력자:
  · 구현체 PostgresStoreQueries (outbound 어댑터) — 정본 구현(PostgresStoreRepository)과
    파일이 갈려 있다(import-linter 독립성 계약이 파일 단위라 서로 import 하지 않는다).
  · ListStoresUsecase / GetStoreDetailUsecase (대시보드 매장 목록·상세).
  · GetStoreStatusSnapshotUsecase (모바일 홈 현황·존별 스냅샷).
  · app.core.ports.contracts.* (매장/대시보드 read model).

여기 오는 기준은 반환 타입이 아니라 **메서드의 성격**이다 — 단일 엔티티(목록 포함)로
답할 수 있으면 정본(`ports/repositories/store_repository.py`)에 남는다.
"""

from typing import Optional, Protocol, runtime_checkable

from app.core.ports.contracts.dashboard import (
    StoreDetailView,
    StoreSummaryView,
)
from app.core.ports.contracts.store import (
    StoreStatusSnapshotView,
    StoreZoneSnapshotView,
)


# runtime_checkable: 구조적 타이핑(덕 타이핑)이라 어댑터가 명시적 상속 없이도
# 이 계약을 만족하는지 isinstance로 런타임 검증 가능 — DI 배선 시 계약 위반 조기 발견용.
@runtime_checkable
class StoreQueries(Protocol):
    """매장 조회(요약 목록·상세·현황 스냅샷) 계약."""

    def list_store_summaries(self) -> list[StoreSummaryView]:
        """전체 매장의 요약(상태·장비 온라인 집계·최신 리딩) 목록.

        매장이 하나도 없으면 빈 리스트다(None이 아니다).
        """
        ...

    def get_store_detail(self, store_id: str) -> Optional[StoreDetailView]:
        """매장 상세(소유자·에어컨·허브·노드·대표 제어정책) projection.

        매장이 없으면 None. 매장이 있고 하위 목록이 비면 빈 리스트를 담아 반환한다.
        """
        ...

    def get_store_status_snapshot(self, store_id: str) -> Optional[StoreStatusSnapshotView]:
        """매장 현황 스냅샷(정책·최신 리딩·중지 요청·최근 반영 시각 집계).

        매장이 없으면 None.

        **"집계 대상 없음"의 표현은 필드마다 다르다** — `StoreStatusSnapshotView` 이 그렇게 생겼다:
          - `active_policy_exists: bool` — 활성 정책이 없으면 **`False`**(None 아님)
          - `ac_count: int` — 에어컨이 없으면 **`0`**(None 아님)
          - 그 밖의 `Optional[...]` 필드(리딩·시각·절감) — 없으면 `None`
        구현체는 앞의 둘을 **반드시 non-null 로 채워라.** None 을 넣으면 pydantic
        ValidationError 로 모바일 홈이 500 이 된다.
        """
        ...

    def list_store_zone_snapshots(self, store_id: str) -> list[StoreZoneSnapshotView]:
        """TG-193: 매장 ACTIVE 에어컨별(zone) 최신 센서 스냅샷.

        페어링된 SENSOR_NODE(nodes.aircon_id) 기준 — 리딩 없는 에어컨도 포함(latest_* None).
        매장이 없거나 ACTIVE 에어컨이 없으면 빈 리스트다.
        """
        ...
