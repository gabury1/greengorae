"""adapters/outbound · PostgresRepository — `WorkOrderQueries` 의 Postgres 구현.

작업서 본체만으로는 답할 수 없는 투영 — 매장명 조인, 장치 목록 조인, 장치 수 집계 —
만 SQLAlchemy Core 문장으로 조립해 올린다(손으로 쓴 질의문을 쓰지 않는다). 쓰기는 없다.

**업무 판정을 하지 않는다.** 필터 값도 상태 어휘도 위에서 정해져 내려오고, 여기는 그것을
술어로 옮겨 걸고 행을 View 로 옮겨 담는 일만 한다.

핵심 책임:
- 목록: 상관 서브쿼리로 작업서별 장치 수를 세고 매장명을 조인해 요약(Summary)으로
- 상세: 장치 스냅샷(mac/name) + 라이브 상태(live_status/node_type) 조인

주요 협력자: 조회 투영(View — WorkOrderDetailView/SummaryView), 공유 투영 조립
(work_order_projections.py), 외부 인프라(SQLAlchemy sessionmaker).
"""

from typing import Optional
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.adapters.outbound.persistence.orm.store import StoreRow
from app.core.adapters.outbound.persistence.orm.work_order import (
    WorkOrderRow,
    WorkOrderDeviceRow,
)
from app.core.adapters.outbound.persistence.work_order_projections import (
    _WORK_ORDER_SELECT_COLUMNS,
    _fetch_detail,
    _work_order_fields,
)
from app.core.adapters.outbound.persistence.write_tx import read_tx
from app.core.domain.models.ops.enums.work_order_status import WorkOrderStatus
from app.core.ports.contracts.work_order import (
    WorkOrderDetailView,
    WorkOrderSummaryView,
)
from app.core.ports.queries.work_order_queries import WorkOrderQueries


class PostgresWorkOrderQueries(WorkOrderQueries):
    """작업서 조회 구현 — 조인·집계 투영만 진다.

    엔진 대신 container 소유의 단일 `sessionmaker`를 주입받는다(정본 work_order 저장소와 동형).
    메서드 하나 = `Session` 하나. 조회 전용이라 쓰기 트랜잭션(`write_tx()`)이 없다 —
    `session_factory()`를 직접 열어 커밋 없이 `with` 종료 시 Session.close()의
    암묵적 rollback으로 닫힌다.

    정본(postgres_work_order_repository.py)과는 **파일 단위로 남남**이다 — import-linter
    독립성 계약이 파일 단위라 서로 import 하지 않는다. 두 쪽이 함께 쓰는 상세 투영 조립은
    접두사 없는 공유 모듈에 있다(work_order_projections.py).
    """

    def __init__(self, session_factory: sessionmaker[Session]):
        self.session_factory = session_factory

    def list_work_orders(
        self,
        status: Optional[WorkOrderStatus] = None,
        store_id: Optional[UUID] = None,
        limit: int = 50,
    ) -> list[WorkOrderSummaryView]:
        """작업서 요약 목록을 예정일·생성순으로 한 페이지 낸다.

        상태 어휘는 도메인 것을 그대로 받는다 — `WorkOrderStatus` 는 `StrEnum` 이라
        비교·바인드에 값이 그대로 실리고, 경계에서 문자열로 풀지 않는다. 전에는 이 자리가
        `Optional[str]` 이라 포트(`WorkOrderQueries.list_work_orders`)가 `WorkOrderStatus`
        를 약속한 것과 시그니처가 갈려 있었다.

        Args:
            status: 상태 필터. `None` 이면 전 상태.
            store_id: 매장 필터. `None` 이면 전 매장.
            limit: 최대 건수.
        Returns:
            요약 투영 목록. 걸리는 행이 없으면 빈 리스트.
        """
        # 상관 서브쿼리로 작업서별 장치 수를 센다(WorkOrderRow를 자동 상관).
        device_count = (
            select(func.count())
            .select_from(WorkOrderDeviceRow)
            .where(WorkOrderDeviceRow.work_order_id == WorkOrderRow.id)
            .scalar_subquery()
        )
        stmt = (
            select(
                *_WORK_ORDER_SELECT_COLUMNS,
                StoreRow.name.label("store_name"),
                device_count.label("device_count"),
            )
            .join(StoreRow, StoreRow.id == WorkOrderRow.store_id)
            .order_by(WorkOrderRow.scheduled_date.asc(), WorkOrderRow.created_at.asc())
            .limit(limit)
        )
        # 선택적 필터 — 값은 바인드 파라미터로만 넘겨 인젝션 차단(Core 파라미터화).
        if status:
            stmt = stmt.where(WorkOrderRow.status == status)
        if store_id:
            stmt = stmt.where(WorkOrderRow.store_id == store_id)
        # 읽기 전용 — 커밋 없이 with 종료 시 Session.close()로 닫는다.
        with self.session_factory() as session:
            rows = session.execute(stmt).all()
        return [
            WorkOrderSummaryView(
                **_work_order_fields(row),
                store_name=row.store_name,
                device_count=row.device_count,
            )
            for row in rows
        ]

    def get_work_order_detail(self, work_order_id: UUID) -> Optional[WorkOrderDetailView]:
        """상세 투영. **주변 `UnitOfWork` 가 있으면 그 트랜잭션 안에서 읽는다.**

        `read_tx()` 를 쓰는 이유가 그것이다(목록 쪽은 `session_factory()` 를 직접 연다).
        작업서 종료(`CompleteWorkOrderUsecase`/`CancelWorkOrderUsecase`)는 정본 U 로
        상태를 바꾼 뒤 **같은 덩어리 안에서** 이 투영을 읽어 응답에 싣는다 — 커밋 뒤로
        미루면 "상태는 바뀌었는데 응답이 500" 경로가 열린다(구 `close` 가 상세를 자기
        트랜잭션 안에서 읽던 이유와 같고, 그 이유만 이쪽으로 옮겨왔다).
        블록 밖에서 부르면 전과 같이 자기 세션을 열어 커밋 없이 닫는다.

        Args:
            work_order_id: 상세를 뽑을 작업서의 PK.
        Returns:
            매장명·장치 목록까지 채운 상세 투영. 그 PK 의 작업서가 없으면 `None` —
            404 번역은 호출자 몫이다(포트 계약).
        """
        with read_tx(self.session_factory) as session:
            return _fetch_detail(session, work_order_id)
