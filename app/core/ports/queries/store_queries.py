"""StoreQueries 포트 — 매장(stores) 도메인의 조회(투영) 계약."""

from typing import Optional, Protocol, runtime_checkable
from uuid import UUID

from app.core.domain.models.store.values.schedule import StoreSchedule
from app.core.ports.contracts.dashboard import StoreDetailView, StoreSummaryView
from app.core.ports.contracts.store import (
    StoreSettingsView,
    StoreStatusSnapshotView,
    StoreAirconSnapshotView,
)


# runtime_checkable: 구조적 타이핑(덕 타이핑)이라 어댑터가 명시적 상속 없이도
# 이 계약을 만족하는지 isinstance로 런타임 검증 가능 — DI 배선 시 계약 위반 조기 발견용.
@runtime_checkable
class StoreQueries(Protocol):
    """매장 조회(존재 판정·설정·스케줄·요약 목록·상세·현황 스냅샷) 계약."""

    def exists(self, store_id: UUID) -> bool:
        """store_id 의 매장이 존재하면 True, 없으면 False.

        **매장 엔티티를 로드하지 않는다.** 없는 매장은 예외가 아니라 False 로
        표현하므로, 호출측이 자신의 도메인 에러로 번역한다(전부
        `StoreErrorCode.STORE_NOT_FOUND`).

        호출자 다섯(`AirconService.create` · `HubService.assign` · `ZoneService.create` ·
        `CreateWorkOrderUsecase.execute` · `RevokeStoreInvitationUsecase.execute`)의 목적은
        하나다 — **FK 위반 500 대신 404 주기.** 그래서 이 슬롯은
        `find(id) -> Store | None` 으로 대체되면 안 된다: 엔티티 재구성이 끼는 순간 그
        다섯이 재구성 실패(깨진 `schedule` JSONB 등)라는 새 실패 모드를 물려받는다. 자세한
        근거는 `ports/repositories/store_repository.py` 모듈 docstring.
        """
        ...

    def get_settings(self, store_id: str) -> Optional[StoreSettingsView]:
        """매장 설정(목표 온도범위·영업시간) 조회. 매장이 없으면 None.

        stores ⨝ control_policies(매장 대표 정책 = `aircon_id IS NULL AND status='ACTIVE'`)
        투영이라 엔티티 하나로 답할 수 없다.

        읽기 경로는 저장된 값을 보존한다(strict write / lenient read) — 범위 밖 legacy
        온도라도 예외로 만들지 않고 그대로 반환한다. 활성 정책이 없거나 저장값이
        비유한(NaN/inf)이면 `temperature_range` 만 None 이다.
        """
        ...

    def get_schedule(self, store_id: str) -> Optional[StoreSchedule]:
        """`stores.schedule` JSONB 를 StoreSchedule 로 파싱해 반환. 매장이 없으면 None.

        **깨진 JSONB(null·비dict·ValidationError)는 빈 `StoreSchedule()` 로 강하하고
        에러 로그를 남긴다.** 그 관용은 **여기서만** 정당하다 — 조회를 500 으로 죽이는
        대신 화면을 띄우는 쪽을 고른 것이고, 되쓰지 않으므로 저장값이 안 다친다.

        NOTE 같은 관용을 쓰기 경로에 복사하지 마라. 정본 U(`StoreRepository.update`)의
        복원은 **엄격**하다 — 통짜 UPDATE 라 관용이 곧 데이터 파괴가 된다(04 §I).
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

    def list_store_aircon_snapshots(self, store_id: str) -> list[StoreAirconSnapshotView]:
        """TG-193: 매장 ACTIVE 에어컨별 최신 센서 스냅샷.

        페어링된 SENSOR_NODE(nodes.aircon_id) 기준 — 리딩 없는 에어컨도 포함(latest_* None).
        매장이 없거나 ACTIVE 에어컨이 없으면 빈 리스트다.

        배정 구역(`zone_id`)도 함께 온다 — 미배정 에어컨은 `None` 이다. 구역 대표 온도가
        이 결과를 구역으로 묶어 내므로(`ListZonesUsecase`), 구현체는 이 값을 **같은 문장**
        으로 실어라. 구역마다 따로 묻는 조회를 열면 그 수가 화면이 그리는 구역 수만큼 는다.
        """
        ...

    def list_store_aircon_snapshots_for_stores(
        self, store_ids: list[str]
    ) -> dict[str, list[StoreAirconSnapshotView]]:
        """여러 매장의 `list_store_aircon_snapshots` 를 한 번에 — 매장 → 그 매장의 스냅숏.

        매장마다 단건판과 같은 목록(같은 차례)이다. ACTIVE 에어컨이 없는 매장은 키가 없다.
        5분 틱이 규칙 구간 존이 있는 매장만 모아 묶음마다 한 번 부른다.
        """
        ...
