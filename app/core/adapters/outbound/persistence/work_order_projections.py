"""work_order 어댑터 두 갈래가 함께 쓰는 작업서 투영(projection) 조립.

정본 저장소(`postgres_work_order_repository.py`)와 조회 구현(`postgres_work_order_queries.py`)이
파일 단위로 갈라지면서 서로를 import 할 수 없게 됐다 — import-linter 독립성 계약이 파일
단위라, 한쪽이 다른 쪽의 private 헬퍼를 부르면 그 계약이 무의미해진다. 그런데 상세 투영
(`WorkOrderDetailView`)은 양쪽이 다 필요하다: 조회 쪽은 상세 조회 자체로, 정본 쪽은
원자 `schedule` 의 **반환값**으로 쓴다.

⚠️ **완료/취소 쪽 사정은 2026-08-02 에 달라졌다.** 전에는 저장소 원자 `close` 가 커밋 전
같은 트랜잭션 안에서 이 투영을 읽어야 했고("상태는 바뀌었는데 500" 경로 차단 — codex
Phase B 지적) 그래서 조회 구현을 부르는 것으로 대체할 수 없었다. 지금은 그 조율이
유스케이스로 나갔고, 조회 구현(`PostgresWorkOrderQueries.get_work_order_detail`)이
`read_tx()` 로 주변 `UnitOfWork` 세션에 합류해 같은 요구를 만족한다. 남은 공유 사유는
원자 `schedule` 하나다 — 그쪽은 커밋 **뒤** 별도 세션으로 읽지만, 파일 단위 독립성
계약 때문에 조회 구현을 import 할 수 없다.

그래서 그 투영 조립만 여기로 끌어올린다 — `row_converters.py`·
`membership_helpers.py`·`device_row_converters.py`와 같은 선례다. `postgres_` 접두사가 없는
파일이라 래칫·독립성 계약 어디에도 걸리지 않는다.

`_fetch_detail`은 원래 저장소 메서드였지만 인스턴스 상태를 하나도 안 쓰고 `session`을 인자로
받고 있었으므로 모듈 함수로 이름 그대로 옮겼다 — 호출자가 세션을 열어(쓰기 트랜잭션 안이든
읽기 전용 세션이든) 넘기는 구조는 그대로다.
"""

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
