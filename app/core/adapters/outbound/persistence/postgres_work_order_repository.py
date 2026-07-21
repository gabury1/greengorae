# ══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Adapters · Outbound(driven)   [폴더: adapters/outbound/persistence]
# 왜 이 레이어인가: 작업서 저장소 포트를 Postgres raw SQL로 '구현'한다. 도메인 개념
#   (WorkOrderDetail 등)을 INSERT/SELECT/UPDATE로 영속화하고, 트랜잭션·행잠금(FOR UPDATE)
#   ·롤백 같은 인프라 관심사를 여기서 진다. 즉 안(application/domain)→바깥(DB)으로 나가는 문.
# 의존 규칙: adapters → domain 방향만 허용. 도메인 모델·common은 import 가능하나
#   application/inbound 어댑터는 참조 금지. DB/SQLAlchemy 의존은 이 레이어에서 끝나야 함.
# 경계 점검: ✅ import는 domain.models.work_order(안쪽 모델)·common.error(크로스커팅)·
#   sqlalchemy/uuid(인프라)뿐 — 유스케이스나 다른 어댑터를 거꾸로 끌어오지 않고,
#   SQL·트랜잭션이 이 파일 밖으로 새지 않아 방향(바깥→안)을 지킨다.
# ═══════════════════════════════════════════════════════
"""설치 작업서(work order) 영속화 어댑터 (driven).

작업서 저장소 포트의 Postgres 구현체. 작업서 생성·목록·완료/취소·상세조회를
raw SQL로 수행하며, 다중 row 삽입과 터미널 전이+매장 승격 같은 원자성 요구를
단일 트랜잭션으로 보장한다.

핵심 책임:
- 생성 시 대상 장치(hub/node)의 mac·name 스냅샷을 같은 트랜잭션으로 복사
- 완료/취소의 터미널 전이를 FOR UPDATE로 직렬화하고, 완료 시 매장을 조건 승격

주요 협력자: 도메인 모델(WorkOrderDetail/Summary/Device/CloseResult),
공통 에러(AppException·DashboardErrorCode), 외부 인프라(SQLAlchemy Engine, uuid7).
"""

from datetime import date
from typing import Optional
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Engine
from uuid6 import uuid7

from app.common.error import AppException, DashboardErrorCode
from app.core.domain.models.work_order import (
    WorkOrderCloseResult,
    WorkOrderDetail,
    WorkOrderDevice,
    WorkOrderSummary,
)

# 목록/상세가 공유하는 work_orders 컬럼 목록 — SELECT마다 "w." 접두를 붙여 재사용한다.
_WORK_ORDER_COLUMNS = (
    "id, store_id, installer_name, installer_phone, scheduled_date, "
    "status, note, completed_at, canceled_at, created_at"
)


class PostgresWorkOrderRepository:
    """설치 작업서 저장소 — raw SQL, 단일 트랜잭션 보장은 여기서 진다."""

    def __init__(self, engine: Engine):
        self.engine = engine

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
        with self.engine.begin() as conn:
            conn.execute(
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
            # usecase 검증 후 장치가 삭제됐다면(rowcount 0) 전체 롤백.
            for hub_id in hub_ids:
                result = conn.execute(
                    text(
                        """
                        INSERT INTO work_order_devices
                            (id, work_order_id, device_kind, hub_id, mac_address, name)
                        SELECT cast(:id as uuid), cast(:wo as uuid), 'HUB',
                               h.id, h.mac_address, h.name
                        FROM hubs h WHERE h.id = cast(:hub as uuid)
                        """
                    ),
                    {"id": str(uuid7()), "wo": work_order_id, "hub": str(hub_id)},
                )
                # SELECT가 0행이면 INSERT도 0행 — 검증-후-삭제된 허브. 커밋 대신 예외로 롤백.
                if result.rowcount == 0:
                    raise AppException(DashboardErrorCode.HUB_NOT_FOUND)
            for node_id in node_ids:
                result = conn.execute(
                    text(
                        """
                        INSERT INTO work_order_devices
                            (id, work_order_id, device_kind, node_id, mac_address, name)
                        SELECT cast(:id as uuid), cast(:wo as uuid), 'NODE',
                               n.id, n.mac_address, n.name
                        FROM nodes n WHERE n.id = cast(:node as uuid)
                        """
                    ),
                    {"id": str(uuid7()), "wo": work_order_id, "node": str(node_id)},
                )
                if result.rowcount == 0:
                    raise AppException(DashboardErrorCode.NODE_NOT_FOUND)

        detail = self.get_work_order_detail(UUID(work_order_id))
        assert detail is not None  # 방금 커밋한 작업서
        return detail

    def list_work_orders(
        self,
        status: Optional[str] = None,
        store_id: Optional[UUID] = None,
        limit: int = 50,
    ) -> list[WorkOrderSummary]:
        # 선택적 필터를 동적 WHERE로 조립 — 값은 바인드 파라미터로만 넘겨 인젝션 차단.
        clauses, params = [], {"limit": limit}
        if status:
            clauses.append("w.status = :status")
            params["status"] = status
        if store_id:
            clauses.append("w.store_id = cast(:store_id as uuid)")
            params["store_id"] = str(store_id)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        with self.engine.connect() as conn:
            rows = (
                conn.execute(
                    text(
                        f"""
                    SELECT {", ".join("w." + c.strip() for c in _WORK_ORDER_COLUMNS.split(","))},
                           s.name AS store_name,
                           (SELECT count(*) FROM work_order_devices d
                             WHERE d.work_order_id = w.id) AS device_count
                    FROM work_orders w
                    JOIN stores s ON s.id = w.store_id
                    {where}
                    ORDER BY w.scheduled_date ASC, w.created_at ASC
                    LIMIT :limit
                    """
                    ),
                    params,
                )
                .mappings()
                .all()
            )
        return [WorkOrderSummary(**dict(row)) for row in rows]

    def complete_work_order(self, work_order_id: UUID) -> WorkOrderCloseResult:
        # 완료 = 터미널 전이 + 매장 승격(ONBOARDING→ACTIVE).
        return self._close(work_order_id, "COMPLETED", promote_store=True)

    def cancel_work_order(self, work_order_id: UUID) -> WorkOrderCloseResult:
        # 취소 = 터미널 전이만, 매장 상태는 건드리지 않음.
        return self._close(work_order_id, "CANCELED", promote_store=False)

    def _close(self, work_order_id: UUID, new_status: str, promote_store: bool) -> WorkOrderCloseResult:
        """터미널 전이 + (완료 시) 매장 승격 + 결과 조회를 단일 트랜잭션으로 처리.

        FOR UPDATE로 같은 작업서의 동시 complete/cancel 경쟁을 직렬화하고,
        승격 시 매장 row도 잠가 store_status를 결정적으로 계산한다.
        매장 승격은 ONBOARDING일 때만 — 이미 ACTIVE면 그대로(멱등),
        INACTIVE/ARCHIVED는 건드리지 않고 완료만 기록한다(스펙 결정).
        결과 detail도 같은 트랜잭션에서 읽는다 — 커밋 후 조회가 실패하면
        "상태는 바뀌었는데 500" 경로가 생기기 때문(codex Phase B 지적).
        """
        with self.engine.begin() as conn:
            row = (
                conn.execute(
                    text(
                        "SELECT id, store_id, status FROM work_orders WHERE id = cast(:id as uuid) FOR UPDATE"
                    ),
                    {"id": str(work_order_id)},
                )
                .mappings()
                .first()
            )
            if row is None:
                return WorkOrderCloseResult(outcome="NOT_FOUND")
            # SCHEDULED만 닫을 수 있음 — 이미 닫힌 작업서는 멱등하게 ALREADY_CLOSED로 반환.
            if row["status"] != "SCHEDULED":
                return WorkOrderCloseResult(outcome="ALREADY_CLOSED")

            # 완료/취소에 따라 찍는 타임스탬프 컬럼이 갈린다.
            ts_column = "completed_at" if new_status == "COMPLETED" else "canceled_at"
            conn.execute(
                text(
                    f"""
                    UPDATE work_orders
                    SET status = :status, {ts_column} = now(), updated_at = now()
                    WHERE id = cast(:id as uuid)
                    """
                ),
                {"id": str(work_order_id), "status": new_status},
            )
            store_status = None
            if promote_store:
                # 매장 row 잠금 → 조건 승격. 동시 매장 상태 변경과 섞여도
                # store_status가 이 트랜잭션이 관측·확정한 값이 되도록.
                locked_status = conn.execute(
                    text("SELECT status FROM stores WHERE id = :sid FOR UPDATE"),
                    {"sid": row["store_id"]},
                ).scalar()
                if locked_status == "ONBOARDING":
                    conn.execute(
                        text("UPDATE stores SET status = 'ACTIVE' WHERE id = :sid"),
                        {"sid": row["store_id"]},
                    )
                    store_status = "ACTIVE"
                else:
                    # 이미 ACTIVE거나 그 외 상태는 그대로 반영(승격 없음).
                    store_status = locked_status

            detail = self._fetch_detail(conn, work_order_id)
        assert detail is not None  # 같은 트랜잭션에서 FOR UPDATE로 존재 확인한 작업서
        return WorkOrderCloseResult(outcome="OK", work_order=detail, store_status=store_status)

    def get_work_order_detail(self, work_order_id: UUID) -> Optional[WorkOrderDetail]:
        with self.engine.connect() as conn:
            return self._fetch_detail(conn, work_order_id)

    def _fetch_detail(self, conn, work_order_id: UUID) -> Optional[WorkOrderDetail]:
        # conn을 인자로 받아 재사용 — 커밋 전 트랜잭션 안(_close)에서도, 독립 조회에서도 같은 경로.
        row = (
            conn.execute(
                text(
                    f"""
                SELECT {", ".join("w." + c.strip() for c in _WORK_ORDER_COLUMNS.split(","))},
                       s.name AS store_name
                FROM work_orders w
                JOIN stores s ON s.id = w.store_id
                WHERE w.id = cast(:id as uuid)
                """
                ),
                {"id": str(work_order_id)},
            )
            .mappings()
            .first()
        )
        if row is None:
            return None
        # 장치는 스냅샷(mac/name)과 함께, 현재 라이브 상태(live_status/node_type)를 조인으로 덧붙인다.
        # device_kind로 hubs/nodes 중 어느 쪽 status를 볼지 분기.
        device_rows = (
            conn.execute(
                text(
                    """
                SELECT d.id, d.device_kind, d.hub_id, d.node_id, d.mac_address, d.name,
                       n.node_type AS live_node_type,
                       CASE WHEN d.device_kind = 'HUB' THEN h.status ELSE n.status END
                           AS live_status
                FROM work_order_devices d
                LEFT JOIN hubs h ON h.id = d.hub_id
                LEFT JOIN nodes n ON n.id = d.node_id
                WHERE d.work_order_id = cast(:id as uuid)
                ORDER BY d.device_kind, d.created_at, d.id
                """
                ),
                {"id": str(work_order_id)},
            )
            .mappings()
            .all()
        )
        devices = [
            WorkOrderDevice(
                id=d["id"],
                hub_id=d["hub_id"],
                node_id=d["node_id"],
                device_kind=d["device_kind"],
                mac_address=d["mac_address"],
                name=d["name"],
                node_type=d["live_node_type"],
                device_status=d["live_status"],
            )
            for d in device_rows
        ]
        return WorkOrderDetail(**{**dict(row), "devices": devices})
