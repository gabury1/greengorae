"""ports · Repository — 설치 작업서(work order)의 영속 계약.

매장 온보딩 설치 작업서를 예약 생성하고, 한 건을 복원하고, 잠근 뒤 되쓰는 계약.
몸통은 비어 있다 — 실제 SQL 은 outbound 어댑터가 지고(의존성 역전), 이 파일은 유스케이스가
의존할 시그니처와 저장 불변식(잠금 뒤 복원 → 콜백 → 통짜 되쓰기, 시각은 DB 시계)만 고정한다.
조인·집계 투영(목록·상세)은 여기 두지 않는다 —
ports.queries.work_order_queries.WorkOrderQueries 소관이다.

슬롯:

    원자   schedule(order, hub_ids, node_ids) -> WorkOrderDetailView
    R      find(work_order_id, *, for_update=False) -> WorkOrder | None
    U      update(work_order_id, mutate) -> WorkOrder

**작업서 전이와 매장 승격은 한 덩어리이되 한 슬롯이 아니다.** 이 포트는 `work_orders` 만
만지고, 둘을 한 트랜잭션으로 묶는 조율은 usecase 가 `UnitOfWork` 안에서 진다
(`application/ops/complete_work_order_usecase.py` · `cancel_work_order_usecase.py`):

    with uow:
        order = work_order_repository.update(id, lambda o: o.complete(now=now))
        store = store_repository.find(order.store_id)
        ...

NOTE **잠그는 순서는 work_orders → stores 다.** 반대로 잡는 경로가 생기면 교착이 열린다.
그 순서를 강제하는 것은 위 usecase 의 문장 순서뿐이다 — 이 포트는 순서를 표현할 수단이
없다.

주요 협력자:
  - ports.contracts.work_order (WorkOrderDetailView) — 원자 `schedule` 의 반환 투영.
  - ports.queries.work_order_queries (WorkOrderQueries) — 같은 어댑터가 함께 만족하는 조회 계약.
  - ports.unit_of_work (UnitOfWork) — 이 포트의 슬롯을 매장 승격과 한 덩어리로 묶는 경계.
  - 이 포트의 구현체는 outbound 어댑터(예: SQLAlchemy 저장소)가 담당.
  - 이 포트의 소비자는 application 유스케이스가 담당.
"""

from typing import Callable, Protocol
from uuid import UUID

from app.core.domain.models.ops.work_order import WorkOrder
from app.core.ports.contracts.work_order import WorkOrderDetailView


class WorkOrderRepository(Protocol):
    """작업서 저장소 계약. 각 슬롯은 자기 문장을 한 트랜잭션 안에서 발행한다.

    NOTE **여러 슬롯을 한 트랜잭션으로 묶는 것은 이 포트가 아니라 `UnitOfWork` 다.**
    `update` 와 매장 승격이 한 덩어리여야 하는 이유(완료는 기록됐는데 매장이 안 올라간
    상태를 안 만든다)는 그 블록이 진다.
    """

    def find(self, work_order_id: UUID, *, for_update: bool = False) -> WorkOrder | None:
        """작업서 하나를 저장값 그대로 복원한다 — 정본 R 슬롯(배치표 §8).

        **`store_id` 인자가 없다.** 설계 규칙 4 — 매장에 안 매달린 엔티티는 경계 인자를
        아예 안 둔다(Member · Membership · RefreshToken · **WorkOrder** · Store 자신).
        `work_orders.store_id` 는 컬럼으로 있지만 그것은 "어느 매장의 설치 작업인가"라는
        속성이지 이 엔티티를 **읽을 권한**의 경계가 아니다. 실물로도 그렇다 —
        `dashboard_router` 의 단건 라우트 셋(`GET /work-orders/{id}` ·
        `POST …/complete` · `POST …/cancel`)은 `Security(get_dashboard_admin_session)`
        하나만 걸고 매장을 아예 안 받는다. 목록은 `store_id` 를 **선택 쿼리 필터**로
        받고, 생성만 경로 파라미터로 받는데 그것은 "어느 매장에 만드나"다.
        죽은 파라미터를 두면 *이 엔티티에 매장 경계가 있다*는 거짓 신호가 된다.
        (다시 재는 명령:
        `grep -Hn "work-orders" app/core/adapters/inbound/dashboard_router.py`
        — `-H` 가 없으면 단일 파일 grep 이 파일명을 안 붙여
        `tests/unit/test_counting_commands_are_alive.py` 의 자기참조 판정이 죽는다.)

        NOTE **`updated_at` 이 select 집합에 있어야 한다.** 옆집인 조회 어댑터의
        `work_order_projections._WORK_ORDER_SELECT_COLUMNS` 는 `updated_at` 을 **안**
        고른다(View 가 그 필드를 안 실어서다). 그 목록을 재사용하면 `WorkOrder` 가
        `updated_at` 필수 필드라 복원이 ValidationError 로 터진다 — 그래서 이 슬롯은
        컬럼 전량(`select(work_orders)`)을 고른다. 정본 U 가 잠글 때 쓰는 SELECT 와
        같은 집합이다.

        NOTE **오늘 `app/` 안에 호출자가 0이다.** 그래도 여는 근거는 이 포트가 이미
        `update` 안에서 **같은 복원**(잠근 행 → `WorkOrder`)을 하고 있고 그 1:1 이
        `_CANON_CRUD_ADAPTERS` 래칫에 걸려 있다는 것이다 — 슬롯이 없으면 그 복원 경로가
        U 안에만 숨어, 작업서 엔티티를 읽어야 하는 다음 호출자가 조회 포트의 View 를
        집어 든다(View 는 `updated_at`·`status` 를 문자열로 싣고 엔티티 판정
        `can_complete()` 를 못 부른다). `postgres_node_repository.find_by` 가 같은 모양의
        선례다(호출부 0으로 열었고 그 사실을 여기 적었다).
        호출부를 세는 명령:
        `grep -rnE "work_order_repository|_work_orders\\." app tests --include=*.py`
        — 그 출력에 `.find(` 가 있는지 본다. 부재를 직접
        grep 하면(`\\.find\\(` 로 좁히면) 빈 출력이 "호출자가 0" 인지 "포트나 속성 철자가
        바뀌었다" 인지 구별해 주지 않는다.

        `for_update` — 세 축은 `StoreRepository.find` 와 같다:
          · **`True` 는 "고칠 셈으로 읽는다"는 뜻이다.** 읽은 값으로 판정해 곧 `update` 를
            부를 자리라면 켠다. 끄고 읽으면 두 문장 사이에 남이 그 행을 바꿀 수 있고,
            그때 판정이 낡는다.
          · **`UnitOfWork` 안에서만 뜻이 있다.** 밖에서 켜면 읽기 세션이 그 자리에서
            끝나며 락이 풀려, 잠근 적 없는 것과 같아진다. 경계를 여는 것은 usecase 다.
          · **켜면 안 고칠 행도 커밋까지 잠근다.** 판정이 거짓으로 나 쓰기를 안 해도 락은
            남는다 — 읽고 끝낼 자리에는 켜지 마라.

        NOTE **기본값이 `False` 라 이 인자는 오늘 계약만 열어 둔 것이다.** 켜는 호출부가
        없고, 켠다고 저절로 닫히는 창도 없다:
          · U(`update`)로 이어지는 갈래 — 그쪽이 자기 락 술어(`id`)로 행을 **다시 읽어**
            mutate 를 먹인다. 이 읽기가 낡아도 되쓰이는 값이 아니라서 결과가 안 갈린다.
          · 행이 아직 없는 갈래 — **0행을 매치한 `SELECT … FOR UPDATE` 는 아무것도 안
            잠근다**(2026-08-06 실 DB 반증: A 가 없는 키를 `FOR UPDATE` 로 잡아도 B 의
            같은 키 INSERT 가 0.00s 로 통과한다. 대조군은 5초 대기). 그러니 `schedule`
            경합은 이 인자로 안 막힌다.
        다시 재는 법 — 두 세션으로:

            A: begin; select … where <없는 키> for update;   -- 0행
            B: begin; insert <같은 키>;                       -- 막히지 않는다

        NOTE **어댑터의 이 슬롯은 오늘 주변 `UnitOfWork` 에 합류하지 않는다.**
        `session_factory()` 를 직접 열어 읽으므로(`postgres_work_order_repository.find`),
        `for_update=True` 로 잡은 락은 그 세션이 닫히며 풀린다. 락을 커밋까지 쥐려면 그
        읽기가 `read_tx()` 로 합류해야 하고, 그것은 이 인자와 별건이다.

        Returns:
            없으면 `None`. 부재는 예외가 아니다 — 404 번역은 호출자 몫이다.
        """
        ...

    def schedule(
        self,
        order: WorkOrder,
        hub_ids: list[UUID],
        node_ids: list[UUID],
    ) -> WorkOrderDetailView:
        """작업서 + 장치 조인(스냅샷 포함)을 단일 트랜잭션으로 INSERT — 원자 `schedule`.

        NOTE **정본 C 가 아니라 원자다.** 어댑터가 발행하는 INSERT 문장을 뽑는 명령:
        `grep -rHn "insert(WorkOrder" app/core/adapters/outbound/persistence/`
        그 출력에 `work_order_devices` 로 가는 자식 INSERT 가 함께 있다. 그것은
        `INSERT … FROM SELECT` 라 **장치 행의 MAC·이름을 복사**하고, 그 SELECT 의 WHERE 에
        매장 경계 술어가 걸린다(아래 문단). 두 테이블 쓰기가 한 트랜잭션이어야 하는
        자리라 정본 C(한 엔티티 = 한 행)로 접히지 않는다 — 쪼개면 반쪽 작업서가 커밋된다.
        `StoreRepository.create` 와 달리 "쪼갤 값이 없어서"가 아니다.

        배치표(§8 "예약 생성(부모 + 스냅샷 자식)")의 축약 표기와 두 군데가 다르고, 둘 다
        일부러다:
          · `schedule(order, devices)` 가 아니라 `hub_ids`·`node_ids` **둘**이다.
            자식 행은 종류마다 다른 컬럼(`hub_id` vs `node_id`)과 **다른 경계 술어**
            (허브는 `hubs.store_id`, 노드는 hubs 조인)로 들어가고 실패 코드도 갈린다
            (HUB_NOT_FOUND / NODE_NOT_FOUND). 한 목록으로 합치면 그 분기가 파이썬으로
            올라온다.
          · 반환이 `WorkOrder` 가 아니라 `WorkOrderDetailView` 다(설계문서 미해결⑥).
            **조회 포트로 못 옮긴다.** 이 투영을 받는 자리를 뽑는 명령:
            `grep -rHn "WorkOrderDetailView" app --include=*.py`
            그 출력에서 반환을 실제로 소비하는 자리는 `CreateWorkOrderUsecase.execute`
            이고, 그 값은 `dashboard_router.create_work_order` 를 거쳐 wire 스냅샷
            (`tests/wire/__snapshots__/dashboard_create_work_order.json`)에 바이트로
            얼어 있다. 커밋 뒤 `WorkOrderQueries.get_work_order_detail` 로 다시 읽어
            채우면 "행은 만들어졌는데 응답이 500" 경로가 열린다 — 같은 모양의 유지
            근거가 `RedeemStoreInvitationUsecase` 의 `SessionContextView` 조립이다
            (그쪽 모듈 docstring 의 NOTE. 재조회하면 그 사이 다른 행을 고를 수 있다).
            그래서 이 투영은 **같은 트랜잭션 안에서** 읽고, 비면
            `WORK_ORDER_NOT_FOUND` 를 올려 INSERT 까지 함께 되돌린다 — `update` 슬롯
            쪽(usecase 가 `UnitOfWork` 안에서 읽는)과 같은 모양이다.

        작업서와 대상 장치(허브/노드) 조인을 단일 트랜잭션으로 묶어,
        설치 대상 스냅샷이 부분 저장되어 반쪽 작업서가 생기는 걸 막는다.

        **왜 스칼라가 아니라 엔티티를 받는가.** 이름 trim 과 세 길이 상한
        (`installer_name` 100 · `installer_phone` 32 · `note` 500), 그리고 "예약 상태로
        태어난다"는 판단의 정본은 `WorkOrder.schedule` 하나여야 한다. 스칼라를 받으면 그
        규칙이 엔티티 · 채널 DTO(`CreateWorkOrderRequest`) · DB CHECK 세 곳으로 갈리고
        정본만 안 불린다. `id` 도 같다 — 엔티티가 `uuid7()` 로 만든 것이 그대로 저장되고,
        어댑터는 따로 만들지 않는다.

        NOTE **엔티티가 들고 온 `created_at`/`updated_at` 은 무시된다.** 그 자리는 **DB
        시계**(`server_default now()`)다 — clock 규약(`app/common/clock.py`) §6 판정이
        `work_orders.created_at` 을 DB 시계 유지로 못박았다((b) 위반: 목록이
        `order_by(scheduled_date asc, created_at asc)` 로 정렬하는데, 전환 경계에서 DB
        시계로 찍힌 옛 행과 앱 시계로 찍힌 새 행이 같은 날짜 안에 섞이면 skew 만큼
        순서가 뒤집힌다). 엔티티가 시각을 들고 오는 이유는 그것이 엔티티의 불변식이기
        때문이지 저장을 지시하기 위해서가 아니다. **나중에 붙일 자리가 아니다** —
        닫는 시각(`update`)과 같은 판정이다.

        **`hub_ids`/`node_ids` 는 엔티티 밖이다 — 일부러다.** `WorkOrder` 에는 장치
        목록 필드가 없고 앞으로도 두지 않는다. 저장되는 자식 행(`work_order_devices`)은
        id 목록이 아니라 **장치 행에서 복사한 스냅샷**(`mac_address`·`name`)이고, 그
        복사는 `INSERT … FROM SELECT` 한 문장 안에서 일어나야 한다. 그리고 그 SELECT 의
        WHERE 에 **매장 경계 술어**가 걸려 있다(실측된 함정: usecase 의 검증은 다른
        트랜잭션이라, 그 사이 허브가 다른 매장으로 옮겨가면 남의 매장 장치의 MAC·이름이
        영구히 박힌다. FK 는 `hubs.id` 만 보므로 DB 가 못 막는다). 엔티티가 장치 목록을
        들고 오게 만들면 그 스냅샷과 경계 검사가 파이썬으로 올라온다 — **경계는 술어로
        친다**는 계약이 깨지는 자리다. 경계의 근거가 되는 `store_id` 는 `order.store_id`
        하나이며, 별도 인자로 두지 않는다(두 개면 갈릴 수 있다).

        Raises:
            AppException(DeviceErrorCode.HUB_NOT_FOUND): hub_ids 중 하나가 매장 검증 이후
                (동시 삭제 등으로) 더 이상 존재하지 않거나 `order.store_id` 소속이
                아닐 때 — 전체가 롤백된다.
            AppException(DeviceErrorCode.NODE_NOT_FOUND): node_ids 중 하나가 같은 이유로
                존재하지 않거나 소속 허브가 그 매장 것이 아닐 때 — 전체가 롤백된다.
        """
        ...

    def update(self, work_order_id: UUID, mutate: Callable[[WorkOrder], None]) -> WorkOrder:
        """대상 행을 잠그고 → 엔티티로 복원 → `mutate` → 통짜 UPDATE → 재구성해 반환.

        콜백은 `WorkOrder.complete` · `WorkOrder.cancel` 이고, 상태 문자열과 "어느 시각
        컬럼에 찍는가"의 정본은 그 두 메서드다. 어댑터는 그 판단의 사본을 갖지 않는다.

        NOTE **시각은 DB 시계다 — 엔티티의 `now` 는 저장되지 않는다.**
        clock 규약(`app/common/clock.py`) §6 판정 (c): `completed_at`/`canceled_at`/
        `updated_at` 을 앱 시계로 옮기면 같은 행의 `created_at`(§6 (b)로 DB 시계에
        묶여 있다 — 목록 정렬 키)과 한 행 안에서 두 시계가 갈린다. 그래서 어댑터는
        **엔티티가 그 자리를 채웠는지 여부만** 읽고 값은 `func.now()` 로 찍는다.
        원자 `schedule` 이 그 비대칭의 선례다(엔티티가 시각을 들고 오되 저장을 지시하지
        않는다).

        NOTE **통짜 UPDATE 다.** `.values()` 가 식별자를 뺀 저장 컬럼을 전부 적는다 —
        빠진 컬럼은 지워지는 게 아니라 **갱신이 조용히 유실**된다. 그 집합은 산문이 아니라
        `tests/unit/test_orm_conventions.py` 의
        `test_whole_row_update_names_every_column_but_the_identifier` 가 스키마와 맞댄다.
        통짜로 되쓰면서도 다른 경로의 쓰기를 되감지 않는 근거는 **같은 문장에서
        `FOR UPDATE` 로 잡은 행**을 복원해 되쓴다는 것이다(잠근 뒤 커밋까지 그 행에 대한
        다른 쓰기는 대기한다). 이 슬롯 밖에서 `work_orders` 를 갱신하는 자리를 뽑는 명령:
        `grep -rHn "update(work_orders)" app --include=*.py`

        Args:
            work_order_id: 대상 작업서. **매장 경계 인자가 없다** — 근거는 `find` 참조.
            mutate: 잠긴 행에서 복원한 엔티티를 받아 제자리에서 바꾸는 콜백.
        Returns:
            갱신된 행으로 재구성한 작업서. 반환형은 `-> WorkOrder` 고정이다(`| None`
            금지) — 대상 부재는 도메인 예외다.
        Raises:
            AppException(OpsErrorCode.WORK_ORDER_NOT_FOUND): 그 작업서가 없으면.
            콜백이 올리는 예외는 그대로 전파된다(예: 이미 닫힌 작업서면
                `WorkOrder.complete` 가 OpsErrorCode.WORK_ORDER_ALREADY_CLOSED).
                그때 UPDATE 는 발행되지 않는다.
        """
        ...
