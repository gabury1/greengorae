"""StoreRepository 포트 — 매장(stores) 도메인의 영속화 계약.

목적: 매장을 읽고 쓰는 core 코드가 God 저장소(SensorRepository)를 거치지 않도록,
      매장 능력을 독립 driven 포트로 분리한다.
주요 협력자:
  · 구현체 PostgresStoreRepository (outbound 어댑터).
  · AirconService.create / HubService.register / CreateWorkOrderUsecase —
    매장 선행 존재 검증에 store_exists 를 쓴다.
  · app.core.application.store.* — 매장 등록·조회·설정·스케줄 능력을 쓴다.
  · app.core.ports.contracts.* (매장/대시보드 read model), domain.models StoreSchedule·TemperatureRange.

WHY get_store_schedule 협력자가 하나 줄었나: ManageOverrideUsecase(오버라이드 생성 가드가
매장 스케줄을 읽던 유일한 프로덕션 호출자)는 「사용처 0 경로 정리」(작업 R, 2026-07-27)로
철거됐다. 상세: postgres_store_repository.py의 save_store_schedule 주석 참조.
"""

from typing import Optional, Protocol
from uuid import UUID

from app.core.domain.models import TemperatureRange
from app.core.domain.models.store.values.schedule import StoreSchedule
from app.core.ports.contracts.dashboard import (
    StoreDetailView,
    StoreSummaryView,
)
from app.core.ports.contracts.store import (
    StoreSettingsView,
    StoreStatusSnapshotView,
    StoreZoneSnapshotView,
)


class StoreRepository(Protocol):
    """매장 등록·조회·설정·스케줄 계약."""

    def store_exists(self, store_id: UUID) -> bool:
        """store_id의 매장이 존재하면 True, 없으면 False.

        매장 엔티티를 로드하지 않고 존재 여부만 판정한다. 없는 매장은 예외가
        아니라 False로 표현하므로, 호출측이 자신의 도메인 에러로 번역한다.
        """
        ...

    def create_store(self, name: str, store_type: str, address: str) -> str:
        """stores 테이블에 신규 매장 INSERT. 생성된 id(uuid str)를 반환한다.

        매장 행과 그 매장의 기본 제어정책 행을 **단일 트랜잭션**으로 함께 쓴다 —
        둘 중 하나만 남는 상태가 되지 않는다. 실패는 예외로 전파한다.
        """
        ...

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

    def get_store_settings(self, store_id: str) -> Optional[StoreSettingsView]:
        """매장 설정(목표 온도범위·영업시간) 조회. 매장이 없으면 None.

        읽기 경로는 저장된 값을 보존한다(strict write / lenient read) — 범위 밖
        legacy 온도라도 예외로 만들지 않고 그대로 반환한다. 활성 정책이 없거나
        저장값이 비유한(NaN/inf)이면 temperature_range 만 None이다.
        """
        ...

    def update_store_temperature_range(
        self,
        store_id: str,
        min_c: float,
        max_c: float,
    ) -> Optional[TemperatureRange]:
        """매장 대표 제어정책의 목표 온도범위를 갱신하고 반영된 값을 반환한다.

        갱신 대상(매장의 활성 제어정책)이 없으면 None — 예외가 아니다.
        입력값 검증은 호출측 책임이고, 반환값은 저장 후 되읽은 값이다.
        """
        ...

    def update_store_business_hours(
        self,
        store_id: str,
        business_hours: dict,
    ) -> Optional[dict]:
        """매장 영업시간(JSONB)을 전체 교체하고 반영된 값을 반환한다.

        매장이 없으면 None — 예외가 아니다. 매장 status로 대상을 거르지 않는다.

        ⚠️ **저장값이 falsy(`{}`·null)면 그대로 돌려주지 않고 빈 스켈레톤을 합성한다**
        (`weekly` 7요일 키가 전부 `None` + `overrides: []`). 소비처가 요일 키 존재를
        전제하고 읽기 때문이다 — 구현체는 이 형태를 지켜라. 즉 반환값은 "DB에 있는 것"이
        아니라 "**항상 같은 모양으로 정규화된 것**"이다.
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

    def get_store_schedule(self, store_id: str) -> Optional[StoreSchedule]:
        """stores.schedule JSONB를 StoreSchedule로 파싱하여 반환.
        매장이 없으면 None. 깨진 JSONB는 ValidationError를 잡아 StoreSchedule()로 강하 + 에러 로그.
        """
        ...

    def save_store_schedule(
        self,
        store_id: str,
        schedule: StoreSchedule,
    ) -> Optional[StoreSchedule]:
        """stores.schedule을 전체 교체(PUT semantics). 매장 없으면 None.

        트랜잭션 경계는 **이 메서드가 소유한다** — 리턴하는 순간 이미 커밋돼 있다.
        따라서 호출자가 이 쓰기를 다른 쓰기와 원자적으로 묶을 수 없다. 스케줄 저장과
        함께 무언가를 더 써야 하면(감사 행 INSERT·business_hours 동기화 등) 호출부에서
        두 번 부르지 말고 **묶어줄 repo 메서드를 새로 만들어라** — 이 레포가 원자성이
        필요할 때 쓰는 방식이다(`work_order_repository.complete_work_order` 참조,
        "단일 트랜잭션"을 계약으로 명시한다).
        """
        ...
