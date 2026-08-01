"""StoreRepository 포트 — 매장(stores) 도메인의 **정본** 영속화 계약.

정본 6슬롯 중 여기 점유자가 있는 것은 **U 하나**다(04 §7 배치표). C/R/find_by/find_all/D
는 비운다 — 점유자 0인 슬롯은 다음 사람이 집어드는 함정이다.

    U     update(store_id, mutate) -> Store      ← update_store_business_hours · save_store_schedule
    원자  provision(store) -> Store              ← create_store (stores + 기본 control_policies)

**`store_id` 인자가 없다.** 매장 자신은 매장 경계에 매달리지 않는다(03 규칙 4). 죽은
파라미터를 "계약 통일"로 두면 *이 엔티티에 매장 경계가 있다*는 거짓 신호가 된다.

WHY R 슬롯(`find`)을 안 여나 — 여기가 이 카드의 핵심 판단이다.
  구 `store_exists(store_id) -> bool` 은 **조회 갈래**로 갔다
  (`app.core.ports.queries.store_queries.StoreQueries.exists`). `find(id) -> Store | None`
  로 대체하면 `Store` 재구성이 끼어들어, 오늘 매장 데이터로 500 이 날 수 없는 세 경로가
  새 실패 모드를 물려받는다:
      domain/services/device/aircon_service.py  · AirconService.create
      domain/services/device/hub_service.py     · HubService.register
      application/ops/create_work_order_usecase.py · CreateWorkOrderUsecase.execute
  그 셋의 목적이 애초에 **"FK 위반 500 대신 404 주기"** 다(각 호출부 주석). 존재 판정에
  행 내용이 필요 없는데 엔티티를 세우면, 예컨대 깨진 `schedule` JSONB 를 가진 매장에
  에어컨을 등록하려는 요청이 404 도 201 도 아닌 500 이 된다. 세는 법:
      grep -rnE 'store_exists|StoreQueries.*exists|\\.exists\\(' app/ --include=*.py

WHY 조회 갈래로 함께 간 슬롯: `get_store_settings`(stores ⨝ control_policies 투영) ·
`get_store_schedule`(관용 파싱). 둘 다 `StoreQueries` 에 있다 — 후자는 **관용 파싱이
읽기 전용이어야 하기 때문**이다(아래 `update` 의 ⚠️ 참조).

주요 협력자:
  · 구현체 PostgresStoreRepository (outbound 어댑터).
  · app.core.application.store.* — 매장 등록·설정·스케줄 쓰기 경로.
  · domain.models.store.Store — 주고받는 엔티티.
"""

from typing import Callable, Protocol
from uuid import UUID

from app.core.domain.models.store.store import Store


class StoreRepository(Protocol):
    """매장 생성(원자)·수정(U) 계약."""

    # ------------------------------------------------------------------ #
    # 원자                                                                 #
    # ------------------------------------------------------------------ #

    def provision(self, store: Store) -> Store:
        """매장 행과 그 매장의 **기본 제어정책 행을 한 트랜잭션**으로 쓴다.

        쪼개지 않는 이유: 둘 중 하나만 남는 상태를 DB 가 막지 않는다 — 결손 상태를
        되메우는 백필 마이그레이션이 실재하는 것이 그 증거다
        (`migrations/versions/20260710_0001_backfill_store_default_control_policies.py`).
        `control_policies` 는 남의 테이블이지만 **원자성이 컬럼 소유권보다 위**다
        (`AirconRepository.decommission` · `HubRepository.release` 와 같은 근거).

        기본값의 정본은 저장소가 아니라 도메인이다 —
        `domain/models/control/values/default_control_policy.py`. 여기서는 그 값을
        참조해 넣기만 한다.

        ⚠️ **`created_at`/`updated_at` 은 엔티티 값을 안 쓴다.** 컬럼
        `server_default now()`(DB 시계)를 받는다. `postgres_store_queries.list_store_summaries`
        가 `order_by(stores.created_at desc)` 로 정렬하므로 앱 시계와 DB 시계가 섞이면
        목록 순서가 이행 경계에서 흔들린다(clock 규약 §6 판정 (b), `WorkOrder.schedule`
        과 같은 자리). 엔티티가 값을 들고 오지만 **저장을 지시하지 않는다** — 그
        비대칭을 재는 것은 산문이 아니라 `tests/unit/test_orm_conventions.py` 의
        `_ATOMIC_CREATE_SLOTS` 다.

        Args:
            store: `Store.register_as_submitted` 가 세운 새 매장(식별자 포함).
        Returns:
            INSERT 의 `RETURNING` 행으로 **재구성한** 매장. 입력 엔티티가 아니다 —
            `floor_area_m2` 가 `numeric(10,2)` 라 저장 시 반올림된 값이 응답 계약이다.
        Raises:
            예외는 그대로 전파한다(번역하는 제약이 오늘 없다).
        """
        ...

    # ------------------------------------------------------------------ #
    # U                                                                    #
    # ------------------------------------------------------------------ #

    def update(self, store_id: UUID, mutate: Callable[[Store], None]) -> Store:
        """대상 행을 잠그고 → 엔티티로 복원 → `mutate` → 통짜 UPDATE → 재구성해 반환.

        구 `update_store_business_hours` 와 `save_store_schedule` 이 여기로 합쳐졌다.
        콜백은 각각 `Store.change_business_hours` · `Store.change_schedule` 이다.

        ⚠️ **복원은 엄격하다 — 깨진 `schedule` JSONB 는 예외로 올린다.**
        구 `get_store_schedule` 은 null·비dict·ValidationError 를 잡아 빈
        `StoreSchedule()` 로 강하했다. 그 관용은 **읽기 전용**이다. U 는 통짜 UPDATE 라
        같은 관용이 여기 있으면 **읽기 전용 관용이 쓰기 파괴가 된다** — 사장님이
        영업시간을 한 번 저장하는 순간 관리자가 넣은 제어 스케줄이 빈 값으로 영구
        저장된다(04 §I). 그래서 여기서는 파싱 실패가 그대로 올라간다. 관용은
        `StoreQueries.get_schedule` 에만 남는다.
        남은 창(닫았다고 쓰지 않는다): 그 경우 이 슬롯은 **번역 없는 500** 을 낸다.
        타입 있는 에러로 바꾸는 것은 별건이고, 지금 고른 것은 "조용한 데이터 파괴보다
        시끄러운 실패" 다.

        반환형은 `-> Store` 고정이다(`| None` 금지, 03 §반환형). 대상 부재는 도메인
        예외(`StoreErrorCode.STORE_NOT_FOUND`)다 — 호출자가 자기 채널의 코드로 번역한다
        (모바일 영업시간 경로는 `MOBILE_SETTINGS_NOT_FOUND` 로 되번역해 wire 계약을
        보존한다. `UpdateStoreBusinessHoursUsecase` 주석 참조).

        Args:
            store_id: 대상 매장. **UUID 다** — 구 계약은 메서드마다 `str`/`UUID` 가
                갈려 있었다.
            mutate: 잠긴 행에서 복원한 엔티티를 받아 제자리에서 바꾸는 콜백.
        Returns:
            갱신된 행으로 재구성한 매장.
        Raises:
            AppException: 그 매장이 없으면 StoreErrorCode.STORE_NOT_FOUND.
            pydantic.ValidationError: 저장된 `schedule` JSONB 가 깨졌을 때(위 ⚠️).
        """
        ...
