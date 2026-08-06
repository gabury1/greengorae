r"""StoreRepository 포트 — 매장(stores) 도메인의 **정본** 영속화 계약.

정본 6슬롯 중 넷을 연다. `find_by`·`delete` 는 비운다 — 이유는 아래.

    C     create(store) -> Store
    R     find(store_id) -> Store | None
    R     find_all(*, status=UNSET) -> list[Store]
    U     update(store_id, mutate) -> Store

**`store_id` 인자가 없다.** 매장 자신은 매장 경계에 매달리지 않는다(03 규칙 4). 죽은
파라미터를 "계약 통일"로 두면 *이 엔티티에 매장 경계가 있다*는 거짓 신호가 된다.

**R 을 연다(2026-08-02).** 전 판본은 `find` 를 안 열었고 근거는 *"존재 판정에 엔티티가
필요 없는데 재구성이 끼면 새 실패 모드가 생긴다"* 였다. 그 근거는 **존재 판정 자리에
한해서** 여전히 참이다 — `AirconService.create`·`HubService.register`·
`CreateWorkOrderUsecase.execute` 는 목적이 "FK 위반 500 대신 404" 라 행 내용이 필요 없고,
깨진 `schedule` JSONB 를 가진 매장에서 엔티티를 세우면 404 도 201 도 아닌 500 이 된다.
**그 자리들은 계속 `StoreQueries.exists` 를 쓴다.** 2026-08-02 에 `RevokeStoreInvitationUsecase`
가 같은 이유로 합류했다 — 연결 키 폐기는 매장 **상태**를 안 보므로 존재만 물으면 된다.

그러나 그것이 *R 슬롯을 안 여는* 근거는 못 된다 — 매장을 **엔티티로 읽어야 하는** 자리가
따로 있고(쓰기 전 복원, 전이 판정, 연결 키 발급의 상태 게이트 — 그쪽은 `status` 가 필요해
존재 판정으로 답이 안 된다), 그때마다 조회 포트가 투영을 돌려주면 도메인 규칙이 그 투영
위에서 다시 짜인다. 존재 판정과 엔티티 읽기는 다른 요구다.
세는 법: `grep -rnE 'store_exists|StoreQueries.*exists|\.exists\(' app/ --include=*.py`

**`find_by` 는 안 연다 — 걸 자연키가 없다.** 실 DB 인덱스가 `pk_stores (id)` 하나뿐이다
(2026-08-02 `pg_indexes` 실측). `id` 조회는 `find` 가 진다.

**`delete` 도 안 연다.** 매장은 지우지 않는다 — 보관(`Store.archive`)이 그 전이다.

투영이 필요한 자리는 계속 `StoreQueries` 다(`get_settings` 의 stores ⨝ control_policies,
`get_schedule` 의 **관용 파싱**, 목록·상세·스냅샷). 관용 파싱이 조회 쪽에 있어야 하는
이유는 아래 `update` 의 ⚠️ 와 짝이다 — 정본은 저장값 그대로 복원한다.

주요 협력자:
  · 구현체 PostgresStoreRepository (outbound 어댑터).
  · app.core.application.store.* — 매장 등록·설정·스케줄 쓰기 경로.
  · domain.models.store.Store — 주고받는 엔티티.
"""

from typing import Callable, Optional, Protocol
from uuid import UUID

from app.core.domain.models.store.enums.store_status import StoreStatus
from app.core.domain.models.store.store import Store
from app.core.ports.repositories.store_scope import UNSET, Unset


class StoreRepository(Protocol):
    """매장 생성·조회·수정 계약."""

    # ------------------------------------------------------------------ #
    # C                                                                    #
    # ------------------------------------------------------------------ #

    def create(self, store: Store) -> Store:
        """매장 한 행을 만든다. **정본 C 다.**

        ⚠️ **오늘은 곁다리 쓰기가 하나 붙어 있다** — 같은 트랜잭션에서 그 매장의 기본
        제어정책(`control_policies`) 한 행도 넣는다. 이름이 `create` 인데 두 테이블을
        쓰는 셈이라, 그 사실을 여기 적어 둔다(아래 근거 문단).

        쪼개지 않는 이유: 둘 중 하나만 남는 상태를 DB 가 막지 않는다 — 결손 상태를
        되메우는 백필 마이그레이션이 실재하는 것이 그 증거다
        (`migrations/versions/20260710_0001_backfill_store_default_control_policies.py`).

        ⚠️ **전 판본이 든 근거 하나는 이제 거짓이다.** 그때는 `HubRepository.release` 를
        "원자성이 컬럼 소유권보다 위"의 선례로 인용했는데, `release` 는 원자성 때문이
        아니라 **트랜잭션 경계가 어댑터에만 있어서** 두 테이블을 한 메서드에 묶고 있었다.
        `UnitOfWork`(`ports/unit_of_work.py`)가 생기면서 그 슬롯은 갈렸다(2026-08-02) —
        허브 쪽은 정본 U, 노드 쪽은 `NodeRepository.unpair_all`.

        **그런데도 여기가 안 갈리는 이유는 다르다: `control_policies` 를 폐기할 예정이다**
        (은수 2026-08-02). 갈라내려면 `ControlPolicy` 엔티티를 세워야 하는데, 없앨 테이블에
        엔티티를 세우면 그 자체가 폐기를 어렵게 한다. 게다가 세워도 **반쪽**이 된다 —
        생성은 도메인 상수를 넣기만 해서 태울 수 있지만, U(`ControlPolicyRepository.retune`)
        의 clamp(`greatest(min, least(default, max))`)는 **저장값을 입력으로 쓰는
        read-modify-write** 라 SQL 밖으로 못 나온다(그쪽 포트 docstring 의 근거 ①).
        생성만 엔티티를 타고 U 는 SQL 인 상태는 다음 사람이 매번 다시 물을 자리다.

        ⚠️ 즉 이 슬롯이 원자로 남는 근거는 **"쪼갤 수 없어서"가 아니라 "쪼갤 값이 없어서"**
        다. 폐기 계획이 바뀌면 이 문단부터 다시 읽어라.

        기본값의 정본은 저장소가 아니라 도메인이다 —
        `domain/models/control/values/default_control_policy.py`. 여기서는 그 값을
        참조해 넣기만 한다.

        ⚠️ **`created_at`/`updated_at` 은 엔티티 값을 안 쓴다.** 컬럼
        `server_default now()`(DB 시계)를 받는다. `postgres_store_queries.list_store_summaries`
        가 `order_by(stores.created_at desc)` 로 정렬하므로 앱 시계와 DB 시계가 섞이면
        목록 순서가 이행 경계에서 흔들린다(clock 규약 §6 판정 (b), `WorkOrder.schedule`
        과 같은 자리). 엔티티가 값을 들고 오지만 **저장을 지시하지 않는다** — 그
        비대칭을 재는 것은 산문이 아니라 `tests/unit/test_orm_conventions.py` 의
        `_CANON_CRUD_ADAPTERS` 여섯째 칸(C 슬롯이 일부러 안 넣어 DB 가 정하는 컬럼)이다.
        개명 전에는 `_ATOMIC_CREATE_SLOTS` 에 있었다 — 이름이 `create` 가 되면서 C 대조의
        사정거리 **안**으로 들어왔고, 같은 대조를 두 곳에서 하지 않는다.

        **이름이 `provision` 이었다**(2026-08-02 개명). 원자 동사를 붙였던 이유가 위
        곁다리 쓰기였는데, 그것이 "쪼갤 수 없어서"가 아니라 "쪼갤 값이 없어서" 남는
        것이라면 슬롯 이름이 그렇게 말하면 안 된다 — 다음 사람이 "이건 원자라 못 건드린다"
        로 읽는다. 곁다리가 사라지는 날 이 슬롯은 이름을 안 바꾸고 그냥 한 행만 쓰게 된다.

        Args:
            store: `Store.register` 가 세운 새 매장(식별자 포함).
        Returns:
            INSERT 의 `RETURNING` 행으로 **재구성한** 매장. 입력 엔티티가 아니다 —
            `floor_area_m2` 가 `numeric(10,2)` 라 저장 시 반올림된 값이 응답 계약이다.
        Raises:
            예외는 그대로 전파한다(번역하는 제약이 오늘 없다).
        """
        ...

    # ------------------------------------------------------------------ #
    # R                                                                    #
    # ------------------------------------------------------------------ #

    def find(self, store_id: UUID, *, for_update: bool = False) -> Optional[Store]:
        """매장 하나를 엔티티로 되찾는다. 없으면 `None`.

        **매장 경계 인자가 없다** — 매장 자신은 매장에 매달리지 않는다(03 규칙 4).

        🔴 **`for_update=True` 는 "고칠 셈으로 읽는다"는 뜻이다.** 읽은 값으로 판정해 곧
        `update` 를 부를 자리라면 켠다 — 끄고 읽으면 그 두 문장 사이에 남이 행을 바꿀 수
        있고, 그때 판정이 낡는다. 켜면 커밋까지 그 행을 쥐므로 같은 값이 보장된다.

        ⚠️ **`UnitOfWork` 안에서만 뜻이 있다.** 밖에서 켜면 읽기 세션이 바로 끝나며 락이
        풀려, 잠근 적 없는 것과 같아진다. 경계를 여는 것은 부르는 usecase 다.
        ⚠️ **켜면 안 고칠 행도 커밋까지 잠근다.** 판정이 거짓으로 나 `update` 를 안 불러도
        락은 남는다 — 그 사이 남의 쓰기가 대기한다. 읽고 끝낼 자리에는 켜지 마라.

        복원은 **저장값 그대로, 엄격하게**다. 관용(깨진 `schedule` JSONB → 빈 값 강하)을
        여기 두면 안 된다 — U 가 통짜 UPDATE 라 그 빈 값이 되쓰여 **제어 스케줄이 영구
        소실**된다. 관용 파싱이 필요한 자리는 조회 포트(`StoreQueries.get_schedule`)다.

        ⚠️ **존재 판정에는 이 슬롯을 쓰지 마라.** `StoreQueries.exists` 가 그 자리다.
        "이 매장이 있나"만 묻는 자리(`AirconService.create`·`HubService.register`·
        `CreateWorkOrderUsecase.execute`·`RevokeStoreInvitationUsecase.execute`)는 목적이
        **FK 위반 500 대신 404** 인데, 여기로 바꾸면 깨진 행을 가진 매장에서 엔티티
        재구성이 터져 **404 도 201 도 아닌 500** 이 된다. 행 내용이 필요 없으면 세우지 마라.
        반대쪽 사례는 `CreateStoreInvitationUsecase.execute` 다 — 발급 가능 여부를
        `status` 로 판정해야 해서 존재 판정으로는 답이 안 되고, 그래서 이 슬롯을 쓴다.
        """
        ...

    def find_all(self, *, status: StoreStatus | Unset = UNSET) -> list[Store]:
        """매장 목록을 엔티티로 준다.

        ⚠️ **경계 인자가 없다.** 다른 `find_all` 은 `store_id` 를 **경계**로 받지만 매장
        자신은 그 경계에 안 매달린다(03 규칙 4 — Store·Member·Membership·RefreshToken·
        WorkOrder 가 그 부류다). 죽은 파라미터를 "계약 통일"로 두면 *이 엔티티에 매장
        경계가 있다*는 거짓 신호가 된다.
        ⚠️ 그 래칫(`test_find_all_filters_default_to_unset_and_the_scope_does_not`)은
        전에 **모든 `find_all` 이 매장에 매달린다**고 전제해 이 슬롯을 "경계 인자가 없다"로
        잡았다. 2026-08-02 구현 전환이 그 전제를 고쳤다 — 매장에 안 매달린 엔티티의 슬롯은
        등록부(`_STORE_UNBOUND_FIND_ALL`)에 적고, 그 자리는 반대로 `store_id` 가 **있으면**
        빨개진다(죽은 경계 인자가 거짓 신호를 낸다).

        선택 필터는 `status` 하나만 연다 — **수요의 증거가 있는 축만 연다**는 규율이다
        (`Node.find_all` 이 세 축을 연 근거와 같다). 목록 화면이 보관 종료 매장을 거르는
        자리가 그 수요다.

        ⚠️ **투영이 필요하면 여기가 아니다.** 매장 요약·상세·스냅샷은 조인과 표시 판정이
        섞인 View 라 `StoreQueries` 가 진다. 이 슬롯은 **저장값 그대로의 엔티티**만 준다.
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
