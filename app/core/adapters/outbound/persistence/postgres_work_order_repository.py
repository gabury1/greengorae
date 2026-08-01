"""설치 작업서(work order) 영속화 어댑터 (driven).

작업서 저장소 포트의 Postgres 구현체. 작업서 생성·완료/취소를 raw SQL로 수행하며,
다중 row 삽입과 터미널 전이+매장 승격 같은 원자성 요구를 단일 트랜잭션으로 보장한다.
목록·상세 조회 투영은 여기 없다 — postgres_work_order_queries.py 소관이며 그쪽과는
파일 단위로 남남이다(import-linter 독립성 계약).

핵심 책임:
- 예약 생성(`schedule`) 시 대상 장치(hub/node)의 mac·name 스냅샷을 같은 트랜잭션으로 복사
- 종료 전이(`close`)를 FOR UPDATE로 직렬화하고, 완료 시 매장을 조건 승격
- 단건 복원(`find`) — 정본 R 슬롯. 저장값 그대로, 컬럼 전량 SELECT

주요 협력자: 도메인 엔티티(WorkOrder — 생성 입력이자, 닫을 수 있는지 판정), read model
(WorkOrderDetailView/CloseResultView), 공유 투영 조립(work_order_projections.py),
공통 에러(AppException·DeviceErrorCode), 외부 인프라(SQLAlchemy sessionmaker, uuid7).
"""

from uuid import UUID

from sqlalchemy import func, insert, literal, select, update
from sqlalchemy.engine import RowMapping
from sqlalchemy.orm import Session, sessionmaker
from uuid6 import uuid7

from app.common.error import AppException, DeviceErrorCode
from app.core.adapters.outbound.persistence.orm.device import HubRow, NodeRow
from app.core.adapters.outbound.persistence.orm.store import StoreRow
from app.core.adapters.outbound.persistence.orm.work_order import (
    WorkOrderRow,
    WorkOrderDeviceRow,
)
from app.core.adapters.outbound.persistence.work_order_projections import _fetch_detail
from app.core.adapters.outbound.persistence.write_tx import write_tx
from app.core.domain.models.ops.enums.work_order_status import WorkOrderStatus
from app.core.domain.models.ops.work_order import WorkOrder
from app.core.ports.contracts.work_order import (
    WorkOrderCloseResultView,
    WorkOrderDetailView,
)
from app.core.ports.repositories.work_order_repository import WorkOrderCloseOutcome


class PostgresWorkOrderRepository:
    """설치 작업서 저장소 — 단일 트랜잭션 보장은 여기서 진다.

    엔진 대신 container 소유의 단일 `sessionmaker`를 주입받는다(member/store 저장소와 동형).
    메서드 하나 = `Session` 하나(open → commit/rollback → close). 쓰기 메서드는
    `write_tx()`(persistence/write_tx.py)로 열어 정상 종료 시 커밋하고, 반환용 상세
    조회는 `session_factory()`를 직접 열어 커밋 없이 `with` 종료 시
    Session.close()의 암묵적 rollback으로 닫힌다.
    """

    def __init__(self, session_factory: sessionmaker[Session]):
        self.session_factory = session_factory

    def find(self, work_order_id: UUID) -> WorkOrder | None:
        """R 슬롯 — 저장값 그대로 복원. 경계 인자가 없는 이유는 포트 docstring 에 있다.

        `select(work_orders)` 로 **컬럼 전량**을 고른다. 옆집 조회 어댑터가 쓰는
        `_WORK_ORDER_SELECT_COLUMNS` 에는 `updated_at` 이 없어 그대로는 엔티티를 못
        세운다 — 그 목록은 View 용이다. 아래 `close` 의 잠그는 SELECT 와 같은 집합이다.

        `.first()` 가 아니라 `.one_or_none()` — 이 슬롯은 "단건"을 반환형(`| None`)으로
        주장하고 그 주장을 지지하는 것은 PK 유일성뿐이다.
        """
        work_orders = WorkOrderRow.__table__
        # 읽기 전용 — 커밋 없이 with 종료 시 Session.close()로 닫는다.
        with self.session_factory() as session:
            row = (
                session.execute(select(work_orders).where(work_orders.c.id == work_order_id))
                .mappings()
                .one_or_none()
            )
        if row is None:
            return None
        return self._work_order(row)

    def schedule(
        self,
        order: WorkOrder,
        hub_ids: list[UUID],
        node_ids: list[UUID],
    ) -> WorkOrderDetailView:
        # 원자 `schedule` — 구 이름 `create_work_order` 의 개명이고 아래 문장들은
        # **한 글자도 안 바뀌었다**(경쟁 조건·사고 이력의 기록이라 원문을 보존한다).
        #
        # 저장할 값은 전부 엔티티가 들고 온다 — `id` 도 여기서 `uuid7()` 을 따로 부르지
        # 않는다(`WorkOrder.schedule` 이 만든 것을 그대로 쓴다). 매장 경계 술어의 근거도
        # `order.store_id` 하나다.
        store_id = order.store_id
        with write_tx(self.session_factory) as session:
            session.execute(
                # ⚠️ **엔티티가 `created_at`/`updated_at` 을 들고 오지만 여기서 안 쓴다.**
                # `.values()` 에 안 넣어 `server_default now()`(DB 시계)를 받는다 —
                # 엔티티가 시각을 들고 오는 것은 그것이 엔티티의 불변식이기 때문이지
                # 저장을 지시하기 위해서가 아니다. 이 비대칭은 clock 규약 §6 판정이고
                # 종착지다("규약이 서면 앱 시계로 옮긴다"가 아니다): 목록이
                # `order_by(scheduled_date asc, created_at asc)` 로 정렬하는데
                # (`postgres_work_order_queries`), 전환 경계에서 DB 시계로 찍힌 옛
                # 행과 앱 시계로 찍힌 새 행이 같은 날짜 안에 섞이면 skew 만큼 순서가
                # 뒤집힌다(판정 (b)). 규약 정본: app/common/clock.py
                #
                # `status` 는 반대로 엔티티 값을 쓴다 — "예약 상태로 태어난다"는 판단은
                # `WorkOrder.schedule` 것이다. 전에는 이 키가 없어 DB `server_default
                # 'SCHEDULED'` 가 그 판단의 실제 주인이었다. `server_default` 는 그대로
                # 둔다 — 앱을 안 거치는 쓰기(마이그레이션·psql)의 백스톱이다.
                #
                # 아래 `.values()` 키 집합은 산문이 아니라 래칫이 스키마와 맞댄다 —
                # `tests/unit/test_orm_conventions.py` 의 `_ATOMIC_CREATE_SLOTS` +
                # `test_atomic_create_names_every_column_but_the_db_owned_ones`
                # (등식: 키 == `work_orders` 컬럼 − {created_at, updated_at, completed_at,
                # canceled_at}). 이 슬롯은 정본 C 가 아니라 원자라 `_CANON_CRUD_ADAPTERS` 의
                # C 래칫 대상이 아니고, 그래서 그쪽 슬롯 칸이 `frozenset()` 이다.
                insert(WorkOrderRow).values(
                    id=order.id,
                    store_id=store_id,
                    installer_name=order.installer_name,
                    installer_phone=order.installer_phone,
                    scheduled_date=order.scheduled_date,
                    status=order.status.value,
                    note=order.note,
                )
            )
            # 스냅샷(mac/name)은 장치 row에서 같은 트랜잭션으로 복사한다.
            # 스냅샷 SELECT 에 **매장 경계를 함께 건다.** usecase 가 이미 경계를 확인했지만
            # 그건 다른 트랜잭션이라, 그 사이에 허브가 다른 매장으로 옮겨가면 남의 매장 장치의
            # MAC·이름이 이 작업서에 영구히 박힌다(FK 는 hubs.id 만 보므로 DB 가 못 막는다 —
            # work_order_devices.hub_id ↔ work_orders.store_id 를 묶는 제약이 없다).
            # 노드는 자체 store_id 가 없어 hubs 조인으로 경계를 친다.
            # 정본 U 슬롯이 "경계 술어를 락 술어에 함께 건다"로 닫은 것과 같은 자리다.
            #
            # usecase 검증 후 장치가 삭제됐다면(삽입 0행) 전체 롤백.
            # returning(id): Core INSERT…FROM SELECT는 psycopg3에서 rowcount를
            # 안 채우고, Session.execute의 ORM 결과엔 rowcount 자체가 없으므로,
            # RETURNING한 행이 있는지(first() is None)로 '검증-후-삭제'를 결정적으로
            # 감지한다(단일 statement 유지 — SELECT-먼저 분할 아님).
            wo_uuid = order.id
            for hub_id in hub_ids:
                result = session.execute(
                    insert(WorkOrderDeviceRow)
                    .from_select(
                        ["id", "work_order_id", "device_kind", "hub_id", "mac_address", "name"],
                        select(
                            literal(uuid7()),
                            literal(wo_uuid),
                            literal("HUB"),
                            HubRow.id,
                            HubRow.mac_address,
                            HubRow.name,
                        ).where(HubRow.id == hub_id, HubRow.store_id == store_id),
                    )
                    .returning(WorkOrderDeviceRow.id)
                )
                # SELECT가 0행이면 INSERT도 0행 → RETURNING도 0행 — 검증-후-삭제된 허브. 커밋 대신 예외로 롤백.
                if result.first() is None:
                    raise AppException(DeviceErrorCode.HUB_NOT_FOUND)
            for node_id in node_ids:
                result = session.execute(
                    insert(WorkOrderDeviceRow)
                    .from_select(
                        ["id", "work_order_id", "device_kind", "node_id", "mac_address", "name"],
                        select(
                            literal(uuid7()),
                            literal(wo_uuid),
                            literal("NODE"),
                            NodeRow.id,
                            NodeRow.mac_address,
                            NodeRow.name,
                        )
                        .select_from(NodeRow)
                        .join(HubRow, HubRow.id == NodeRow.hub_id)
                        .where(NodeRow.id == node_id, HubRow.store_id == store_id),
                    )
                    .returning(WorkOrderDeviceRow.id)
                )
                if result.first() is None:
                    raise AppException(DeviceErrorCode.NODE_NOT_FOUND)

        # 읽기 전용 — 커밋 없이 with 종료 시 Session.close()로 닫는다.
        with self.session_factory() as session:
            detail = _fetch_detail(session, order.id)
        assert detail is not None  # 방금 커밋한 작업서
        return detail

    @staticmethod
    def _work_order(row: RowMapping) -> WorkOrder:
        """잠근 행 → 엔티티 복원. 저장값 그대로 — 표시 판정도 관용 강하도 없다.

        `work_orders` 컬럼 집합과 `WorkOrder` 필드 집합이 정확히 1:1 이라 `**row` 로 선다.
        그 1:1 은 산문이 아니라 드리프트 래칫이 지킨다
        (`tests/unit/test_orm_conventions.py` 의 `_CANON_CRUD_ADAPTERS` 등록부).
        pydantic 기본이 `extra='ignore'` 라, 컬럼이 하나 늘고 엔티티가 안 따라오면
        여기서는 예외 없이 조용히 버려진다 — 그래서 래칫이 유일한 그물이다.
        """
        return WorkOrder(**row)

    def close(
        self,
        work_order_id: UUID,
        *,
        outcome: WorkOrderCloseOutcome,
    ) -> WorkOrderCloseResultView:
        """터미널 전이 + (완료 시) 매장 승격 + 결과 조회를 단일 트랜잭션으로 처리.

        FOR UPDATE로 같은 작업서의 동시 complete/cancel 경쟁을 직렬화하고,
        승격 시 매장 row도 잠가 store_status를 결정적으로 계산한다.
        매장 승격은 ONBOARDING일 때만 — 이미 ACTIVE면 그대로(멱등),
        INACTIVE/ARCHIVED는 건드리지 않고 완료만 기록한다(스펙 결정).
        결과 detail도 같은 트랜잭션에서 읽는다 — 커밋 후 조회가 실패하면
        "상태는 바뀌었는데 500" 경로가 생기기 때문(codex Phase B 지적).

        구 `complete_work_order`/`cancel_work_order` 는 이 한 문장의 두 인자였다.
        아래 잠금·전이·승격·재조회 문장과 주석은 구 `_close` 에서 **그대로 옮긴 것**이다
        (경쟁 조건과 사고 이력의 기록이라 원문을 보존한다). 바뀐 것은 둘이다:
        ① 잠그는 SELECT 의 컬럼 집합이 넓어졌다(세 컬럼 → 전 컬럼) — 그 행으로 엔티티를
           세워 "닫을 수 있나"를 엔티티가 답하게 하려고. **전이 실행(UPDATE)은 그대로 여기 있다.**
        ② `.first()` → `.one_or_none()`. PK 조회라 오늘 발동하지 않지만, 이 슬롯이
           단건을 주장하는 근거는 PK 유일성뿐이고 `.first()` 는 그 주장이 깨져도 침묵한다.
        """
        # outcome 이 곧 목표 상태다 — 어느 시각 컬럼에 찍고 매장을 승격할지가 여기서 갈린다.
        # 포트가 Literal 로 좁혀 두었지만 런타임 호출자까지 막지는 못하므로 여기서 닫는다.
        # 먼저 정본 enum 으로 좁힌다: StrEnum 이라 값이 같은 맨 str 도 `==` 는 통과하는데
        # `is` 는 안 통과해, 안 좁히면 "COMPLETED" 문자열이 취소로 떨어지는 조용한 오답이 된다.
        # SCHEDULED 는 종료 상태가 아니라 여기 들어올 수 없다.
        target = WorkOrderStatus(outcome)
        if target not in (WorkOrderStatus.COMPLETED, WorkOrderStatus.CANCELED):
            raise ValueError(f"close 의 outcome 은 COMPLETED|CANCELED 뿐이다: {outcome!r}")
        # 완료 = 터미널 전이 + 매장 승격(ONBOARDING→ACTIVE).
        # 취소 = 터미널 전이만, 매장 상태는 건드리지 않음.
        promote_store = target is WorkOrderStatus.COMPLETED

        work_orders = WorkOrderRow.__table__
        with write_tx(self.session_factory) as session:
            # 작업서 row를 FOR UPDATE로 잠가 동시 complete/cancel 경쟁을 직렬화.
            # 컬럼 전량을 잠근 채로 읽는다 — 상태 판정을 엔티티가 지려면 엔티티를 세울 수
            # 있어야 하고, 그 SELECT 는 락 술어와 **같은 문장**이어야 판정이 낡지 않는다.
            # (Core `select(테이블)` 이라 `work_orders.status` 로 렌더된다 — 통합테스트
            #  test_w12 의 지연 훅이 이 SELECT 를 그 문자열로 특정한다.)
            row = (
                session.execute(
                    select(work_orders).where(work_orders.c.id == work_order_id).with_for_update()
                )
                .mappings()
                .one_or_none()
            )
            if row is None:
                return WorkOrderCloseResultView(outcome="NOT_FOUND")
            # SCHEDULED만 닫을 수 있음 — 이미 닫힌 작업서는 멱등하게 ALREADY_CLOSED로 반환.
            # 그 판정은 엔티티가 진다(`can_complete`/`can_cancel`). 전에는 여기서
            # `row.status != "SCHEDULED"` 로 직접 했고, 엔티티 docstring 이 그때부터
            # "저장소가 그 판정을 부르게 되면 걷는다"고 자리를 잡아 두고 있었다.
            order = self._work_order(row)
            if target is WorkOrderStatus.COMPLETED:
                can_close = order.can_complete()
            else:
                can_close = order.can_cancel()
            if not can_close:
                return WorkOrderCloseResultView(outcome="ALREADY_CLOSED")

            # 완료/취소에 따라 찍는 타임스탬프 컬럼이 갈린다.
            #
            # ⚠️ 닫는 시각도 `updated_at` 도 **DB 시계**다 — 앱 시계로 옮기지 않는다
            # (clock 규약 §4 의 (c)). `WorkOrder.complete()`/`cancel()` 이 `now` 인자를
            # 받으므로 "그 값을 여기 `.values()` 에 이으면 되겠다"로 읽히기 쉬운데,
            # 그러면 같은 UPDATE 의 `updated_at` 과 같은 행의 `created_at`(둘 다 DB
            # 시계, 후자는 목록 정렬 키라 판정 (b) 로도 묶여 있다 — `schedule`
            # 주석)이 닫는 시각 하나와 갈린다. 위 `order` 는 **판정용**이고 저장용이
            # 아니다. 규약 정본: app/common/clock.py
            ts_column = "completed_at" if target is WorkOrderStatus.COMPLETED else "canceled_at"
            session.execute(
                update(WorkOrderRow)
                .where(WorkOrderRow.id == work_order_id)
                .values({"status": target.value, ts_column: func.now(), "updated_at": func.now()})
            )
            store_status = None
            if promote_store:
                # 매장 row 잠금 → 조건 승격. 동시 매장 상태 변경과 섞여도
                # store_status가 이 트랜잭션이 관측·확정한 값이 되도록.
                locked_status = session.execute(
                    select(StoreRow.status).where(StoreRow.id == order.store_id).with_for_update()
                ).scalar()
                if locked_status == "ONBOARDING":
                    session.execute(
                        update(StoreRow).where(StoreRow.id == order.store_id).values(status="ACTIVE")
                    )
                    store_status = "ACTIVE"
                else:
                    # 이미 ACTIVE거나 그 외 상태는 그대로 반영(승격 없음).
                    store_status = locked_status

            detail = _fetch_detail(session, work_order_id)
        assert detail is not None  # 같은 트랜잭션에서 FOR UPDATE로 존재 확인한 작업서
        return WorkOrderCloseResultView(
            outcome="OK",
            work_order=detail,
            store_status=store_status,
        )
