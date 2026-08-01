"""작업서(work order) 저장소 포트 — 정본.

목적: 매장 온보딩 설치 작업서의 생성·완료·취소를 위한 영속성 계약 정의.
핵심책임: DB 구현을 모른 채, 유스케이스가 필요로 하는 저장소 연산의 시그니처와
          트랜잭션/상태전이 불변식(단일 트랜잭션, ONBOARDING→ACTIVE 멱등 승격 등)을
          문서로 고정한다. 조인·집계 투영(목록·상세)은 여기 두지 않는다 —
          ports.queries.work_order_queries.WorkOrderQueries 소관.
주요 협력자:
  - ports.read_models.work_order (WorkOrderDetailView/CloseResultView) — 반환 read model.
  - ports.queries.work_order_queries (WorkOrderQueries) — 같은 어댑터가 함께 만족하는 조회 계약.
  - 이 포트의 구현체는 outbound 어댑터(예: SQLAlchemy 저장소)가 담당.
  - 이 포트의 소비자는 application 유스케이스가 담당.
"""

from typing import Literal, Protocol
from uuid import UUID

from app.core.domain.models.ops.enums.work_order_status import WorkOrderStatus
from app.core.domain.models.ops.work_order import WorkOrder
from app.core.ports.contracts.work_order import (
    WorkOrderCloseResultView,
    WorkOrderDetailView,
)


# `close` 가 갈 수 있는 종료 상태. SCHEDULED 는 종료가 아니므로 여기 없다 —
# 타입으로 막아 두면 어댑터가 "그 외" 를 런타임에 해석할 일이 안 생긴다.
WorkOrderCloseOutcome = Literal[WorkOrderStatus.COMPLETED, WorkOrderStatus.CANCELED]


class WorkOrderRepository(Protocol):
    """작업서 저장소 계약. 각 변경 연산은 단일 트랜잭션으로 원자적으로 수행된다."""

    def find(self, work_order_id: UUID) -> WorkOrder | None:
        """작업서 하나를 저장값 그대로 복원한다 — 정본 R 슬롯(배치표 §8, 신규).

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

        ⚠️ **`updated_at` 이 select 집합에 있어야 한다.** 옆집인 조회 어댑터의
        `work_order_projections._WORK_ORDER_SELECT_COLUMNS` 는 `updated_at` 을 **안**
        고른다(View 가 그 필드를 안 실어서다). 그 목록을 재사용하면 `WorkOrder` 가
        `updated_at` 필수 필드라 복원이 ValidationError 로 터진다 — 그래서 이 슬롯은
        컬럼 전량(`select(work_orders)`)을 고른다. 원자 `close` 가 잠글 때 쓰는 SELECT 와
        같은 집합이다.

        ⚠️ **오늘 `app/` 안에 호출자가 0이다.** 그래도 여는 근거는 이 포트가 이미
        `close` 안에서 **같은 복원**(`WorkOrder(**row)`)을 하고 있고 그 1:1 이
        `_CANON_CRUD_ADAPTERS` 래칫에 걸려 있다는 것이다 — 슬롯이 없으면 그 복원 경로가
        원자 안에만 숨어, 작업서 엔티티를 읽어야 하는 다음 호출자가 조회 포트의 View 를
        집어 든다(View 는 `updated_at`·`status` 를 문자열로 싣고 엔티티 판정
        `can_complete()` 를 못 부른다). `postgres_node_repository.find_by` 가 같은 모양의
        선례다(호출부 0으로 열었고 그 사실을 여기 적었다).
        호출부를 세는 명령:
        `grep -rnE "work_order_repository|_work_orders\\." app tests --include=*.py`
        — 그 출력에 `.find(` 가 있는지 본다. 부재를 직접
        grep 하면(`\\.find\\(` 로 좁히면) 빈 출력이 "호출자가 0" 인지 "포트나 속성 철자가
        바뀌었다" 인지 구별해 주지 않는다.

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

        구 이름은 `create_work_order`. **개명이고 로직·계약은 그대로다**(배치표 §8:
        "예약 생성(부모 + 스냅샷 자식)"). 배치표의 축약 표기와 두 군데가 다르고, 둘 다
        일부러다:
          · `schedule(order, devices)` 가 아니라 `hub_ids`·`node_ids` **둘**이다.
            자식 행은 종류마다 다른 컬럼(`hub_id` vs `node_id`)과 **다른 경계 술어**
            (허브는 `hubs.store_id`, 노드는 hubs 조인)로 들어가고 실패 코드도 갈린다
            (HUB_NOT_FOUND / NODE_NOT_FOUND). 한 목록으로 합치면 그 분기가 파이썬으로
            올라온다.
          · 반환이 `WorkOrder` 가 아니라 `WorkOrderDetailView` 다. `close` 와 **같은
            예외**(설계문서 미해결⑥)이며 이유도 같다 — 응답이 wire 스냅샷
            (`dashboard_create_work_order.json`)에 바이트로 얼어 있고, 커밋 후 조회로
            밀면 "행은 만들어졌는데 500" 경로가 열린다.

        작업서와 대상 장치(허브/노드) 조인을 단일 트랜잭션으로 묶어,
        설치 대상 스냅샷이 부분 저장되어 반쪽 작업서가 생기는 걸 막는다.

        **왜 엔티티를 받는가.** 전에는 `store_id`·`installer_name`·`installer_phone`·
        `scheduled_date`·`note` 다섯 스칼라를 받았고, 그래서 **`WorkOrder.schedule` 의
        프로덕션 호출부가 0이었다.** 이름 trim 과 세 길이 상한(`installer_name` 100 ·
        `installer_phone` 32 · `note` 500), 그리고 "예약 상태로 태어난다"는 판단이
        엔티티 · 채널 DTO(`CreateWorkOrderRequest`) · DB CHECK 세 곳에 복제돼 있었고
        정본만 안 불렸다(2026-08-01 `Hub.provision`/`Node.provision` · 2026-07-31
        `Aircon.register` 와 같은 병이다 — 그때도 호출부가 0이었다).
        `id` 도 마찬가지다: 엔티티가 `uuid7()` 로 만들고, 어댑터도 따로 `uuid7()` 을
        불러 그 둘이 같다는 보장이 계약에 없었다. 이제 저장되는 것은 엔티티의 `id` 다.

        ⚠️ **엔티티가 들고 온 `created_at`/`updated_at` 은 무시된다.** 그 자리는 **DB
        시계**(`server_default now()`)다 — clock 규약(`app/common/clock.py`) §6 판정이
        `work_orders.created_at` 을 DB 시계 유지로 못박았다((b) 위반: 목록이
        `order_by(scheduled_date asc, created_at asc)` 로 정렬하는데, 전환 경계에서 DB
        시계로 찍힌 옛 행과 앱 시계로 찍힌 새 행이 같은 날짜 안에 섞이면 skew 만큼
        순서가 뒤집힌다). 엔티티가 시각을 들고 오는 이유는 그것이 엔티티의 불변식이기
        때문이지 저장을 지시하기 위해서가 아니다. **나중에 붙일 자리가 아니다** —
        닫는 시각(`close`)과 같은 판정이다.

        **`hub_ids`/`node_ids` 는 엔티티 밖이다 — 일부러다.** `WorkOrder` 에는 장치
        목록 필드가 없고 앞으로도 두지 않는다. 저장되는 자식 행(`work_order_devices`)은
        id 목록이 아니라 **장치 행에서 복사한 스냅샷**(`mac_address`·`name`)이고, 그
        복사는 `INSERT … FROM SELECT` 한 문장 안에서 일어나야 한다. 그리고 그 SELECT 의
        WHERE 에 **매장 경계 술어**가 걸려 있다(2026-07-31 S2 halt: usecase 의 검증은
        다른 트랜잭션이라, 그 사이 허브가 다른 매장으로 옮겨가면 남의 매장 장치의
        MAC·이름이 영구히 박힌다. FK 는 `hubs.id` 만 보므로 DB 가 못 막는다). 엔티티가
        장치 목록을 들고 오게 만들면 그 스냅샷과 경계 검사가 파이썬으로 올라온다 —
        **경계는 술어로 친다**는 계약이 깨지는 자리다. 경계의 근거가 되는 `store_id` 는
        `order.store_id` 하나이며, 별도 인자로 두지 않는다(두 개면 갈릴 수 있다).

        Raises:
            AppException(DeviceErrorCode.HUB_NOT_FOUND): hub_ids 중 하나가 매장 검증 이후
                (동시 삭제 등으로) 더 이상 존재하지 않거나 `order.store_id` 소속이
                아닐 때 — 전체가 롤백된다.
            AppException(DeviceErrorCode.NODE_NOT_FOUND): node_ids 중 하나가 같은 이유로
                존재하지 않거나 소속 허브가 그 매장 것이 아닐 때 — 전체가 롤백된다.
        """
        ...

    def close(
        self,
        work_order_id: UUID,
        *,
        outcome: WorkOrderCloseOutcome,
    ) -> WorkOrderCloseResultView:
        """운영 측 종료 전이 — 단일 트랜잭션: SCHEDULED → outcome + 그 시각 기록.

        구 `complete_work_order`/`cancel_work_order` 를 합친 자리다. 둘은 "어느 컬럼에
        시각을 찍는가"와 "매장을 승격하는가"만 달랐고 잠금·판정·재조회는 같은 문장이었다 —
        갈라 두면 그 공통 부분이 두 벌이 되어 한쪽만 고쳐지는 자리가 된다.

        outcome=COMPLETED:
            completed_at 기록 + 매장이 ONBOARDING이면 ACTIVE로 전환(그 외 상태는 그대로
            두는 멱등 승격). 작업서 완료와 매장 승격을 한 트랜잭션에 묶어, 매장이
            ONBOARDING일 때만 ACTIVE로 올리고 그 외 상태는 건드리지 않아 재호출해도
            결과가 같다.
        outcome=CANCELED:
            canceled_at 기록. **매장 상태 불변** — 취소는 온보딩 승격의 트리거가 아니다.

        작업서가 없거나 이미 종료 상태여도 예외를 던지지 않는다 — outcome
        (NOT_FOUND/ALREADY_CLOSED)으로 반환해 호출측이 그 값으로 판정한다.
        (반환값의 `outcome` 필드는 이 인자와 다른 축이다: 인자는 "어디로 닫나",
        반환은 "닫혔나".)

        ⚠️ 반환형이 조회 투영(`WorkOrderCloseResultView`)인 것은 **정본 포트의 명시적
        예외 2건 중 하나**다(설계문서 미해결⑥). 상세를 커밋 후 조회로 밀면 "상태는
        바뀌었는데 500" 경로가 되열리기 때문에, 같은 트랜잭션 안에서 읽어 돌려준다.
        """
        ...
