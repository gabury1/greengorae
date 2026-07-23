"""설치 작업서(work order) 영속화 어댑터 (driven).

작업서 저장소 포트의 Postgres 구현체. 작업서 생성·목록·완료/취소·상세조회를
raw SQL로 수행하며, 다중 row 삽입과 터미널 전이+매장 승격 같은 원자성 요구를
단일 트랜잭션으로 보장한다.

핵심 책임:
- 생성 시 대상 장치(hub/node)의 mac·name 스냅샷을 같은 트랜잭션으로 복사
- 완료/취소의 터미널 전이를 FOR UPDATE로 직렬화하고, 완료 시 매장을 조건 승격

주요 협력자: 도메인 모델(WorkOrderDetail/Summary/Device/CloseResult),
공통 에러(AppException·DashboardErrorCode), 외부 인프라(SQLAlchemy sessionmaker, uuid7).
"""

from datetime import date
from typing import Optional
from uuid import UUID

from sqlalchemy import case, func, insert, literal, select, text, update
from sqlalchemy.orm import Session, sessionmaker
from uuid6 import uuid7

from app.common.error import AppException, DashboardErrorCode
from app.core.adapters.outbound.persistence.orm.device import Hub, Node
from app.core.adapters.outbound.persistence.orm.store import Store
from app.core.adapters.outbound.persistence.orm.work_order import (
    WorkOrder,
    WorkOrderDevice as WorkOrderDeviceEntity,
)
from app.core.domain.models.work_order import (
    WorkOrderCloseResult,
    WorkOrderDetail,
    WorkOrderDevice,
    WorkOrderSummary,
)

# 목록/상세가 공유하는 work_orders 컬럼 — 엔티티 속성을 그대로 select해 WorkOrder(Summary/Detail)로 매핑한다.
_WORK_ORDER_SELECT_COLUMNS = (
    WorkOrder.id,
    WorkOrder.store_id,
    WorkOrder.installer_name,
    WorkOrder.installer_phone,
    WorkOrder.scheduled_date,
    WorkOrder.status,
    WorkOrder.note,
    WorkOrder.completed_at,
    WorkOrder.canceled_at,
    WorkOrder.created_at,
)


def _work_order_fields(row) -> dict:
    """SELECT한 work_orders 컬럼 row를 WorkOrder(Summary/Detail) 공통 필드 dict로."""
    return {
        "id": row.id,
        "store_id": row.store_id,
        "installer_name": row.installer_name,
        "installer_phone": row.installer_phone,
        "scheduled_date": row.scheduled_date,
        "status": row.status,
        "note": row.note,
        "completed_at": row.completed_at,
        "canceled_at": row.canceled_at,
        "created_at": row.created_at,
    }


class PostgresWorkOrderRepository:
    """설치 작업서 저장소 — 단일 트랜잭션 보장은 여기서 진다.

    엔진 대신 container 소유의 단일 `sessionmaker`를 주입받는다(member/store 저장소와 동형).
    메서드 하나 = `Session` 하나(open → commit/rollback → close). 쓰기 메서드는
    `session.commit()`으로 명시 커밋하고, 읽기 메서드는 커밋 없이 `with` 종료 시
    Session.close()의 암묵적 rollback으로 닫힌다.
    """

    def __init__(self, session_factory: sessionmaker[Session]):
        self.session_factory = session_factory

    def create_work_order(
        self,
        store_id: UUID,
        installer_name: str,
        installer_phone: Optional[str],
        scheduled_date: date,
        note: Optional[str],
        hub_ids: list[UUID],
        node_ids: list[UUID],
    ) -> WorkOrderDetail:
        work_order_id = str(uuid7())
        with self.session_factory() as session:
            session.execute(
                text(
                    """
                    INSERT INTO work_orders
                        (id, store_id, installer_name, installer_phone, scheduled_date, note)
                    VALUES (cast(:id as uuid), cast(:store_id as uuid),
                            :installer_name, :installer_phone, :scheduled_date, :note)
                    """
                ),
                {
                    "id": work_order_id,
                    "store_id": str(store_id),
                    "installer_name": installer_name,
                    "installer_phone": installer_phone,
                    "scheduled_date": scheduled_date,
                    "note": note,
                },
            )
            # 스냅샷(mac/name)은 장치 row에서 같은 트랜잭션으로 복사한다.
            # usecase 검증 후 장치가 삭제됐다면(삽입 0행) 전체 롤백.
            # returning(id): Core INSERT…FROM SELECT는 psycopg3에서 rowcount를
            # 안 채우고, Session.execute의 ORM 결과엔 rowcount 자체가 없으므로,
            # RETURNING한 행이 있는지(first() is None)로 '검증-후-삭제'를 결정적으로
            # 감지한다(단일 statement 유지 — SELECT-먼저 분할 아님).
            wo_uuid = UUID(work_order_id)
            for hub_id in hub_ids:
                result = session.execute(
                    insert(WorkOrderDeviceEntity)
                    .from_select(
                        ["id", "work_order_id", "device_kind", "hub_id", "mac_address", "name"],
                        select(
                            literal(uuid7()),
                            literal(wo_uuid),
                            literal("HUB"),
                            Hub.id,
                            Hub.mac_address,
                            Hub.name,
                        ).where(Hub.id == hub_id),
                    )
                    .returning(WorkOrderDeviceEntity.id)
                )
                # SELECT가 0행이면 INSERT도 0행 → RETURNING도 0행 — 검증-후-삭제된 허브. 커밋 대신 예외로 롤백.
                if result.first() is None:
                    raise AppException(DashboardErrorCode.HUB_NOT_FOUND)
            for node_id in node_ids:
                result = session.execute(
                    insert(WorkOrderDeviceEntity)
                    .from_select(
                        ["id", "work_order_id", "device_kind", "node_id", "mac_address", "name"],
                        select(
                            literal(uuid7()),
                            literal(wo_uuid),
                            literal("NODE"),
                            Node.id,
                            Node.mac_address,
                            Node.name,
                        ).where(Node.id == node_id),
                    )
                    .returning(WorkOrderDeviceEntity.id)
                )
                if result.first() is None:
                    raise AppException(DashboardErrorCode.NODE_NOT_FOUND)
            # engine.begin()의 자동 커밋과 달리 Session은 명시 커밋해야 쓰기가 살아남는다
            # (예외 발생 시엔 커밋 전에 with 종료 → Session.close()의 rollback으로 전체 롤백).
            session.commit()

        detail = self.get_work_order_detail(UUID(work_order_id))
        assert detail is not None  # 방금 커밋한 작업서
        return detail

    def list_work_orders(
        self,
        status: Optional[str] = None,
        store_id: Optional[UUID] = None,
        limit: int = 50,
    ) -> list[WorkOrderSummary]:
        # 상관 서브쿼리로 작업서별 장치 수를 센다(WorkOrder를 자동 상관).
        device_count = (
            select(func.count())
            .select_from(WorkOrderDeviceEntity)
            .where(WorkOrderDeviceEntity.work_order_id == WorkOrder.id)
            .scalar_subquery()
        )
        stmt = (
            select(
                *_WORK_ORDER_SELECT_COLUMNS,
                Store.name.label("store_name"),
                device_count.label("device_count"),
            )
            .join(Store, Store.id == WorkOrder.store_id)
            .order_by(WorkOrder.scheduled_date.asc(), WorkOrder.created_at.asc())
            .limit(limit)
        )
        # 선택적 필터 — 값은 바인드 파라미터로만 넘겨 인젝션 차단(Core 파라미터화).
        if status:
            stmt = stmt.where(WorkOrder.status == status)
        if store_id:
            stmt = stmt.where(WorkOrder.store_id == store_id)
        # 읽기 전용 — 커밋 없이 with 종료 시 Session.close()로 닫는다.
        with self.session_factory() as session:
            rows = session.execute(stmt).all()
        return [
            WorkOrderSummary(
                **_work_order_fields(row),
                store_name=row.store_name,
                device_count=row.device_count,
            )
            for row in rows
        ]

    def complete_work_order(self, work_order_id: UUID) -> WorkOrderCloseResult:
        # 완료 = 터미널 전이 + 매장 승격(ONBOARDING→ACTIVE).
        return self._close(work_order_id, "COMPLETED", promote_store=True)

    def cancel_work_order(self, work_order_id: UUID) -> WorkOrderCloseResult:
        # 취소 = 터미널 전이만, 매장 상태는 건드리지 않음.
        return self._close(work_order_id, "CANCELED", promote_store=False)

    def _close(
        self,
        work_order_id: UUID,
        new_status: str,
        promote_store: bool,
    ) -> WorkOrderCloseResult:
        """터미널 전이 + (완료 시) 매장 승격 + 결과 조회를 단일 트랜잭션으로 처리.

        FOR UPDATE로 같은 작업서의 동시 complete/cancel 경쟁을 직렬화하고,
        승격 시 매장 row도 잠가 store_status를 결정적으로 계산한다.
        매장 승격은 ONBOARDING일 때만 — 이미 ACTIVE면 그대로(멱등),
        INACTIVE/ARCHIVED는 건드리지 않고 완료만 기록한다(스펙 결정).
        결과 detail도 같은 트랜잭션에서 읽는다 — 커밋 후 조회가 실패하면
        "상태는 바뀌었는데 500" 경로가 생기기 때문(codex Phase B 지적).
        """
        with self.session_factory() as session:
            # 작업서 row를 FOR UPDATE로 잠가 동시 complete/cancel 경쟁을 직렬화.
            row = session.execute(
                select(WorkOrder.id, WorkOrder.store_id, WorkOrder.status)
                .where(WorkOrder.id == work_order_id)
                .with_for_update()
            ).first()
            if row is None:
                return WorkOrderCloseResult(outcome="NOT_FOUND")
            # SCHEDULED만 닫을 수 있음 — 이미 닫힌 작업서는 멱등하게 ALREADY_CLOSED로 반환.
            if row.status != "SCHEDULED":
                return WorkOrderCloseResult(outcome="ALREADY_CLOSED")

            # 완료/취소에 따라 찍는 타임스탬프 컬럼이 갈린다.
            ts_column = "completed_at" if new_status == "COMPLETED" else "canceled_at"
            session.execute(
                update(WorkOrder)
                .where(WorkOrder.id == work_order_id)
                .values({"status": new_status, ts_column: func.now(), "updated_at": func.now()})
            )
            store_status = None
            if promote_store:
                # 매장 row 잠금 → 조건 승격. 동시 매장 상태 변경과 섞여도
                # store_status가 이 트랜잭션이 관측·확정한 값이 되도록.
                locked_status = session.execute(
                    select(Store.status).where(Store.id == row.store_id).with_for_update()
                ).scalar()
                if locked_status == "ONBOARDING":
                    session.execute(update(Store).where(Store.id == row.store_id).values(status="ACTIVE"))
                    store_status = "ACTIVE"
                else:
                    # 이미 ACTIVE거나 그 외 상태는 그대로 반영(승격 없음).
                    store_status = locked_status

            detail = self._fetch_detail(session, work_order_id)
            # 커밋 전 같은 트랜잭션에서 결과를 읽고 나서 명시 커밋(engine.begin() 자동 커밋 대체).
            session.commit()
        assert detail is not None  # 같은 트랜잭션에서 FOR UPDATE로 존재 확인한 작업서
        return WorkOrderCloseResult(
            outcome="OK",
            work_order=detail,
            store_status=store_status,
        )

    def get_work_order_detail(self, work_order_id: UUID) -> Optional[WorkOrderDetail]:
        # 읽기 전용 — 커밋 없이 with 종료 시 Session.close()로 닫는다.
        with self.session_factory() as session:
            return self._fetch_detail(session, work_order_id)

    def _fetch_detail(self, session: Session, work_order_id: UUID) -> Optional[WorkOrderDetail]:
        # session을 인자로 받아 재사용 — 커밋 전 트랜잭션 안(_close)에서도, 독립 조회에서도 같은 경로.
        row = session.execute(
            select(*_WORK_ORDER_SELECT_COLUMNS, Store.name.label("store_name"))
            .join(Store, Store.id == WorkOrder.store_id)
            .where(WorkOrder.id == work_order_id)
        ).first()
        if row is None:
            return None
        # 장치는 스냅샷(mac/name)과 함께, 현재 라이브 상태(live_status/node_type)를 조인으로 덧붙인다.
        # device_kind로 hubs/nodes 중 어느 쪽 status를 볼지 case()로 분기, 조인은 outerjoin.
        device_rows = session.execute(
            select(
                WorkOrderDeviceEntity.id,
                WorkOrderDeviceEntity.device_kind,
                WorkOrderDeviceEntity.hub_id,
                WorkOrderDeviceEntity.node_id,
                WorkOrderDeviceEntity.mac_address,
                WorkOrderDeviceEntity.name,
                Node.node_type.label("live_node_type"),
                case(
                    (WorkOrderDeviceEntity.device_kind == "HUB", Hub.status),
                    else_=Node.status,
                ).label("live_status"),
            )
            .outerjoin(Hub, Hub.id == WorkOrderDeviceEntity.hub_id)
            .outerjoin(Node, Node.id == WorkOrderDeviceEntity.node_id)
            .where(WorkOrderDeviceEntity.work_order_id == work_order_id)
            .order_by(
                WorkOrderDeviceEntity.device_kind,
                WorkOrderDeviceEntity.created_at,
                WorkOrderDeviceEntity.id,
            )
        ).all()
        devices = [
            WorkOrderDevice(
                id=d.id,
                hub_id=d.hub_id,
                node_id=d.node_id,
                device_kind=d.device_kind,
                mac_address=d.mac_address,
                name=d.name,
                node_type=d.live_node_type,
                device_status=d.live_status,
            )
            for d in device_rows
        ]
        return WorkOrderDetail(**_work_order_fields(row), store_name=row.store_name, devices=devices)
