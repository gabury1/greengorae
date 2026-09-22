"""work_order 어댑터 두 갈래가 함께 쓰는 작업서 투영(projection) 조립."""

from typing import Optional
from uuid import UUID

from sqlalchemy import case, select
from sqlalchemy.orm import Session

from app.core.adapters.outbound.persistence.orm.device import HubRow, NodeRow
from app.core.adapters.outbound.persistence.orm.store import StoreRow
from app.core.adapters.outbound.persistence.orm.work_order import (
    WorkOrderRow,
    WorkOrderDeviceRow,
)
from app.core.ports.contracts.work_order import (
    WorkOrderDetailView,
    WorkOrderDeviceView,
)

# 목록/상세가 공유하는 work_orders 컬럼 — 엔티티 속성을 그대로 select해 WorkOrder(Summary/Detail)View로 매핑한다.
_WORK_ORDER_SELECT_COLUMNS = (
    WorkOrderRow.id,
    WorkOrderRow.store_id,
    WorkOrderRow.installer_name,
    WorkOrderRow.installer_phone,
    WorkOrderRow.scheduled_date,
    WorkOrderRow.status,
    WorkOrderRow.note,
    WorkOrderRow.completed_at,
    WorkOrderRow.canceled_at,
    WorkOrderRow.created_at,
)


def _work_order_fields(row) -> dict:
    """SELECT한 work_orders 컬럼 row를 WorkOrder(Summary/Detail)View 공통 필드 dict로."""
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


def _fetch_detail(session: Session, work_order_id: UUID) -> Optional[WorkOrderDetailView]:
    """상세 투영 하나를 조립한다 — **세션을 인자로 받아** 두 어댑터가 같은 경로를 쓴다.

    커밋 전 트랜잭션 안(`UnitOfWork` 에 합류한 조회)에서도 독립 조회에서도 같은 문장이
    돌고, 세션을 어디서 얻는지는 부르는 쪽이 정한다. 그 작업서가 없으면 `None` 이다.
    """
    row = session.execute(
        select(*_WORK_ORDER_SELECT_COLUMNS, StoreRow.name.label("store_name"))
        .join(StoreRow, StoreRow.id == WorkOrderRow.store_id)
        .where(WorkOrderRow.id == work_order_id)
    ).first()
    if row is None:
        return None
    # 장치는 스냅샷(mac/name)과 함께, 현재 라이브 상태(live_status/node_type)를 조인으로 덧붙인다.
    # device_kind로 hubs/nodes 중 어느 쪽 status를 볼지 case()로 분기, 조인은 outerjoin.
    device_rows = session.execute(
        select(
            WorkOrderDeviceRow.id,
            WorkOrderDeviceRow.device_kind,
            WorkOrderDeviceRow.hub_id,
            WorkOrderDeviceRow.node_id,
            WorkOrderDeviceRow.mac_address,
            WorkOrderDeviceRow.name,
            NodeRow.node_type.label("live_node_type"),
            case(
                (WorkOrderDeviceRow.device_kind == "HUB", HubRow.status),
                else_=NodeRow.status,
            ).label("live_status"),
        )
        .outerjoin(HubRow, HubRow.id == WorkOrderDeviceRow.hub_id)
        .outerjoin(NodeRow, NodeRow.id == WorkOrderDeviceRow.node_id)
        .where(WorkOrderDeviceRow.work_order_id == work_order_id)
        .order_by(
            WorkOrderDeviceRow.device_kind,
            WorkOrderDeviceRow.created_at,
            WorkOrderDeviceRow.id,
        )
    ).all()
    devices = [
        WorkOrderDeviceView(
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
    return WorkOrderDetailView(**_work_order_fields(row), store_name=row.store_name, devices=devices)
