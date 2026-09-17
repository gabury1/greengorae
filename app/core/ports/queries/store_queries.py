"""StoreQueries 포트 — 매장(stores) 도메인의 조회(투영) 계약.

목적: 엔티티 하나로 답할 수 없는 것(여러 엔티티를 조인한 투영·집계·화면 전용 조립)을
      정본 포트(StoreRepository)에서 떼어내, 조회 전용 계약으로 따로 세운다.
      정본이 엔티티를 주고받는 자리이므로, 저장소가 View 조립소가 되지 않도록 자리를 가른다.
주요 협력자:
  · 구현체 PostgresStoreQueries (outbound 어댑터) — 정본 구현(PostgresStoreRepository)과
    파일이 갈려 있다(import-linter 독립성 계약이 파일 단위라 서로 import 하지 않는다).
  · ListStoresUsecase / GetStoreDetailUsecase (대시보드 매장 목록·상세).
  · GetMobileHomeUsecase (모바일 홈 현황·에어컨별 스냅샷).
  · app.core.ports.contracts.* (매장/대시보드 read model).

여기 오는 기준은 반환 타입이 아니라 **메서드의 성격**이다 — 단일 엔티티(목록 포함)로
답할 수 있으면 정본(`ports/repositories/store_repository.py`)에 남는다.

셋 다 "엔티티를 세우면 손해가 나는 읽기" 다:
  · `exists`      — 존재 판정에 행 내용이 필요 없다. 엔티티로 답하면 `Store` 재구성이
                    끼어들어, 오늘 500 이 날 수 없는 세 선행검증 경로가 새 실패 모드를
                    물려받는다(정본 포트 모듈 docstring 에 좌표).
  · `get_settings`— stores ⨝ control_policies 투영이라 엔티티 하나로 못 답한다.
  · `get_schedule`— **관용 파싱이 여기서만 정당하다.** 깨진 JSONB 를 빈 값으로 강하하는
                    것은 읽기 전용이고, 같은 관용이 쓰기(U)에 있으면 통짜 UPDATE 가
                    그 빈 값을 영구 저장한다(04 §I). 그래서 엄격한 짝이 정본 U 에,
                    관용이 여기에 있다.

NOTE **`store_id` 타입이 이 포트 안에서 갈려 있다 — 닫지 않았다.** `exists` 만 `UUID` 이고
나머지는 `str` 이다. 세는 법:
`grep -HnE 'def .*store_id' app/core/ports/queries/store_queries.py`
(`-H` 는 장식이 아니다 — 단일 파일을 훑는 grep 은 파일명을 안 붙이고, 그러면
`tests/unit/test_counting_commands_are_alive.py` 가 이 명령의 자기참조를 못 잰다.)

  · `exists` 가 `UUID` 인 이유: 호출자가 **이미 `UUID` 를 들고 있다**
    (`AirconService.create` · `HubService.assign` · `CreateWorkOrderUsecase.execute` 의
    `store_id: UUID`). `str` 로 맞추면 그 자리마다 `str(...)` 이 생기고 타입 정보를 잃는다.
  · 나머지가 `str` 인 이유: 호출자가 **문자열을 들고 있다**. 대시보드 조회 라우트가
    `store_id: str` 로 받고(`GET /dashboard/stores/{store_id}/schedule`), 모바일은
    `MobileSession.store_id` 가 `str` 이다. 여기를 `UUID` 로 바꾸면 그 경계마다
    `UUID(...)` 가 생기는데, **라우터 쪽은 사용자 입력이라 도달 가능한 `ValueError`**
    가 된다. 오늘 그 라우트의 비-UUID 입력은 번역 없는 500 이고, 그 창은 **안 닫혔다**
    (라우트 선언을 `UUID` 로 바꿔 422 로 거르는 것이 닫는 방법이다 — 쓰기 쪽
    `PUT /schedule` 은 이미 그렇게 닫혀 있다).

정본 쪽(`StoreRepository`·`ControlPolicyRepository`)은 `UUID` 로 통일돼 있다 — 갈린 것은
이 조회 포트 안이다.
"""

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
