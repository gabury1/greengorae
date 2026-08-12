"""adapters/outbound · PostgresRepository — `WorkOrderRepository` 의 Postgres 구현.

설치 작업서(work order) 저장소 포트의 구현체. 예약 생성(원자)과 정본 R·U 슬롯을
SQLAlchemy Core 문장으로 수행한다(손으로 쓴 질의문을 쓰지 않는다). 목록·상세 조회 투영은
여기 없다 — postgres_work_order_queries.py 소관이며 그쪽과는 파일 단위로 남남이다
(import-linter 독립성 계약).

**업무 판정을 하지 않는다.** 값 규칙과 상태 전이는 `WorkOrder` 엔티티가, 조율은 usecase 가
이미 걸었고 여기는 행↔엔티티 변환과 저장소 왕복만 진다.

핵심 책임:
- 예약 생성(`schedule`) 시 대상 장치(hub/node)의 mac·name 스냅샷을 같은 트랜잭션으로 복사
- 단건 복원(`find`) — 정본 R 슬롯. 저장값 그대로, 컬럼 전량 SELECT
- 잠금 뒤 복원 → 콜백 → 통짜 되쓰기(`update`) — 정본 U 슬롯

NOTE **`stores` 를 안 만진다.** 매장 승격은 남의 애그리거트라 여기서 상태 리터럴을
비교하거나 쓰지 않는다 — `Store.activate()`/`can_activate()` 와 `StoreStatus` 를 건너뛰는
경로가 되기 때문이다. 그 조율은 `CompleteWorkOrderUsecase` 가 `UnitOfWork` 안에서 진다.

주요 협력자: 도메인 엔티티(WorkOrder — 생성 입력이자 전이 실행자), 조회 투영
(View — WorkOrderDetailView), 공유 투영 조립(work_order_projections.py),
공통 에러(AppException·DeviceErrorCode·OpsErrorCode),
외부 인프라(SQLAlchemy sessionmaker, uuid7).
"""

from datetime import datetime
from typing import Callable, Optional
from uuid import UUID

from sqlalchemy import func, insert, literal, select, update
from sqlalchemy.engine import RowMapping
from sqlalchemy.orm import Session, sessionmaker
from uuid6 import uuid7

from app.common.error import AppException, DeviceErrorCode, OpsErrorCode
from app.core.adapters.outbound.persistence.orm.device import HubRow, NodeRow
from app.core.adapters.outbound.persistence.orm.work_order import (
    WorkOrderRow,
    WorkOrderDeviceRow,
)
from app.core.adapters.outbound.persistence.support.work_order_projections import _fetch_detail
from app.core.adapters.outbound.persistence.write_tx import write_tx
from app.core.domain.models.ops.work_order import WorkOrder
from app.core.ports.contracts.work_order import WorkOrderDetailView


class PostgresWorkOrderRepository:
    """설치 작업서 저장소 — 단일 트랜잭션 보장은 여기서 진다.

    엔진 대신 container 소유의 단일 `sessionmaker`를 주입받는다(member/store 저장소와 동형).
    메서드 하나 = `Session` 하나(open → commit/rollback → close). 쓰기 메서드는
    `write_tx()`(persistence/write_tx.py)로 열어 정상 종료 시 커밋하고, 반환용 상세
    조회는 `session_factory()`를 직접 열어 커밋 없이 `with` 종료 시
    Session.close()의 암묵적 rollback으로 닫힌다.

    NOTE `write_tx()` 는 **주변 `UnitOfWork` 가 있으면 그 트랜잭션에 합류하고 커밋하지
    않는다.** `update` 가 매장 승격과 한 덩어리로 묶이는 것이 그 합류다 — 이 파일은
    그 사실을 몰라도 된다.

    NOTE **읽기 슬롯(`find`)은 합류하지 않는다.** `session_factory()` 를 직접 열므로
    `UnitOfWork` 블록 안에서 불러도 별도 트랜잭션이다. 합류하는 읽기가 필요해지면
    `read_tx()` 로 바꿔야 하고, 그때까지 `for_update=True` 는 이 호출이 끝나면 풀리는
    락이다(포트 docstring 의 NOTE).
    """

    def __init__(self, session_factory: sessionmaker[Session]):
        self.session_factory = session_factory

    def find(self, work_order_id: UUID, *, for_update: bool = False) -> WorkOrder | None:
        """R 슬롯 — 저장값 그대로 복원. 경계 인자가 없는 이유는 포트 docstring 에 있다.

        `select(work_orders)` 로 **컬럼 전량**을 고른다. 옆집 조회 어댑터가 쓰는
        `_WORK_ORDER_SELECT_COLUMNS` 에는 `updated_at` 이 없어 그대로는 엔티티를 못
        세운다 — 그 목록은 View 용이다. 아래 정본 U 가 잠그는 SELECT 와 같은 집합이다.

        `.first()` 가 아니라 `.one_or_none()` — 이 슬롯은 "단건"을 반환형(`| None`)으로
        주장하고 그 주장을 지지하는 것은 PK 유일성뿐이다.

        Args:
            work_order_id: 복원할 작업서의 PK.
            for_update: 켜면 `SELECT … FOR UPDATE` 로 그 행을 잠근 채 읽는다. 계약은
                포트 docstring 이 진다 — 오늘 켜는 호출부는 없다.
        Returns:
            저장값 그대로 세운 작업서. 그 PK 의 행이 없으면 `None` — 부재는 예외가
            아니고 404 번역은 호출자 몫이다(포트 계약).
        """
        work_orders = WorkOrderRow.__table__
        statement = select(work_orders).where(work_orders.c.id == work_order_id)
        if for_update:
            # 고칠 셈으로 읽는 자리 — 커밋까지 이 행을 쥔다(포트 docstring). 매치하는
            # 행이 없으면 잠기는 것도 없다: 신규 삽입 경합은 이것으로 안 막힌다.
            statement = statement.with_for_update()
        # 읽기 전용 — 커밋 없이 with 종료 시 Session.close()로 닫는다.
        with self.session_factory() as session:
            row = session.execute(statement).mappings().one_or_none()
        if row is None:
            return None
        return self._work_order(row)

    def schedule(
        self,
        order: WorkOrder,
        hub_ids: list[UUID],
        node_ids: list[UUID],
    ) -> WorkOrderDetailView:
        """작업서 행 + 장치 스냅샷 자식 행을 한 트랜잭션으로 INSERT — 원자 `schedule`.

        저장할 값은 전부 엔티티가 들고 온다 — `id` 도 여기서 `uuid7()` 을 따로 부르지
        않는다(`WorkOrder.schedule` 이 만든 것을 그대로 쓴다). 매장 경계 술어의 근거도
        `order.store_id` 하나다.

        Args:
            order: 저장할 작업서. 값 규칙·`id`·초기 상태는 엔티티가 이미 세웠다.
            hub_ids: 스냅샷을 뜰 허브. `order.store_id` 소속인 것만 통과한다.
            node_ids: 스냅샷을 뜰 노드. 소속 허브가 `order.store_id` 것이어야 통과한다.
        Returns:
            방금 만든 작업서의 상세 투영. **같은 트랜잭션 안에서** 읽으므로 못 읽으면
            INSERT 까지 함께 롤백된다.
        Raises:
            AppException(DeviceErrorCode.HUB_NOT_FOUND): `hub_ids` 중 하나가 더 이상
                없거나 그 매장 소속이 아닐 때 — 작업서까지 통째로 롤백된다.
            AppException(OpsErrorCode.WORK_ORDER_NOT_FOUND): 방금 넣은 행의 상세를 못
                읽을 때 — 오늘 도달 불가다(본문 주석).
            AppException(DeviceErrorCode.NODE_NOT_FOUND): `node_ids` 중 하나가 같은
                이유로 통과하지 못할 때 — 작업서까지 통째로 롤백된다.
        """
        store_id = order.store_id
        with write_tx(self.session_factory) as session:
            session.execute(
                # NOTE **엔티티가 `created_at`/`updated_at` 을 들고 오지만 여기서 안 쓴다.**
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
                # `WorkOrder.schedule` 것이다. DB `server_default 'SCHEDULED'` 는 그대로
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

            # 상세를 **같은 트랜잭션 안에서** 읽는다. 블록이 닫힌 뒤 새 세션으로 읽고
            # `assert` 로 막는 모양으로 되돌리면 셋을 잃는다:
            # ① 커밋 뒤라 못 읽어도 작업서는 이미 만들어져 있다(되돌릴 수 없다)
            # ② `assert` 는 `-O` 로 뜨면 사라져 `None` 이 `-> WorkOrderDetailView` 자리로
            #    나가고, 라우터가 `success(None)` 을 200 으로 내보낸다
            # ③ `AssertionError` 는 예외 핸들러가 안 잡아 무번역 500 이 된다
            detail = _fetch_detail(session, order.id)
            if detail is None:
                # 오늘 도달 불가다 — 방금 이 트랜잭션에서 넣은 행이고, 매장 조인은
                # FK `fk_work_orders_store_id_stores`(NO ACTION)가 지킨다. 그래도 남기는
                # 이유는 도달하면 INSERT 까지 함께 롤백되어야 하기 때문이다.
                raise AppException(OpsErrorCode.WORK_ORDER_NOT_FOUND)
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

    @staticmethod
    def _stamp(stored: Optional[datetime], mutated: Optional[datetime]):
        """시각 컬럼 하나의 저장값 — **엔티티가 그 자리를 채웠는지 여부만** 읽는다.

        "완료면 `completed_at`, 취소면 `canceled_at`" 이라는 짝짓기의 정본은 엔티티다
        (`WorkOrder.complete`/`cancel`). 그 짝짓기를 어댑터가 다시 쓰면 판단이 두 벌이
        되므로, 이 함수는 **어느 컬럼인지를 고르지 않는다** — 호출부가 컬럼별로 부른다.

        **값은 엔티티 것을 안 쓴다.** `work_orders` 의 시각은 DB 시계가 종착지다
        (clock 규약 §6 판정 (c) — 같은 행의 `created_at` 이 목록 정렬 키라 (b) 로
        묶여 있고, 한 행 안에서 두 시계가 갈리면 안 된다). 그래서 "비어 있던 자리를
        엔티티가 채웠다" 는 사실만 `func.now()` 로 옮긴다.

        이미 값이 있던 자리는 **저장값을 그대로 되쓴다** — 재전이가 시각을 다시 찍지
        않는다는 뜻이고, 오늘 그 경로는 엔티티가 `WORK_ORDER_ALREADY_CLOSED` 로 먼저
        막는다. 엔티티가 채워진 시각을 `None` 으로 되돌리는 전이는 없다.
        """
        if stored is None and mutated is not None:
            return func.now()
        return stored

    def update(self, work_order_id: UUID, mutate: Callable[[WorkOrder], None]) -> WorkOrder:
        """U 슬롯 — 잠그고 → 복원 → `mutate` → 통짜 UPDATE → 재구성해 반환.

        **전이 실행은 콜백이 진다.** 상태 문자열도 시각 컬럼 선택도
        `WorkOrder.complete`/`cancel` 이 정하고, 어댑터는 `.values({"status": …})` 로
        상태를 직접 쓰지 않는다 — 판정만 엔티티에 묻고 쓰기는 어댑터가 하면 같은 규칙이
        두 곳에 살게 된다.

        매장 승격은 여기 없다 — `CompleteWorkOrderUsecase` 가 `UnitOfWork` 안에서
        `StoreRepository` 로 한다. 잠그는 순서(work_orders → stores)는 그 문장 순서다.

        Args:
            work_order_id: 잠그고 되쓸 작업서의 PK.
            mutate: 잠근 행에서 복원한 엔티티를 제자리에서 바꾸는 콜백
                (`WorkOrder.complete` · `WorkOrder.cancel`).
        Returns:
            되쓴 행으로 재구성한 작업서. `| None` 이 아니다 — 대상 부재는 예외다.
        Raises:
            AppException(OpsErrorCode.WORK_ORDER_NOT_FOUND): 그 PK 의 작업서가 없으면.
            콜백이 올리는 예외는 그대로 전파된다 — 이미 닫힌 작업서면
                `WorkOrder.complete`/`cancel` 이 OpsErrorCode.WORK_ORDER_ALREADY_CLOSED
                를 던지고, 그때 UPDATE 는 발행되지 않는다.
        """
        work_orders = WorkOrderRow.__table__
        with write_tx(self.session_factory) as session:
            # (1) 작업서 row를 FOR UPDATE로 잠가 동시 complete/cancel 경쟁을 직렬화.
            #     컬럼 전량을 잠근 채로 읽는다 — 전이를 엔티티가 지려면 엔티티를 세울 수
            #     있어야 하고, 그 SELECT 는 락 술어와 **같은 문장**이어야 판정이 낡지 않는다.
            #     (Core `select(테이블)` 이라 `work_orders.status` 로 렌더된다 — 통합테스트
            #      test_w12 의 지연 훅이 이 SELECT 를 그 문자열로 특정한다.)
            #     `.first()` 가 아니라 `.one_or_none()` — 단건 주장의 근거는 PK 유일성뿐이고
            #     `.first()` 는 그 주장이 깨져도 침묵한다.
            locked = (
                session.execute(
                    select(work_orders).where(work_orders.c.id == work_order_id).with_for_update()
                )
                .mappings()
                .one_or_none()
            )
            if locked is None:
                raise AppException(OpsErrorCode.WORK_ORDER_NOT_FOUND)

            # (2) 잠근 행 → 엔티티 복원. (3) 콜백. 이미 닫힌 작업서면 여기서
            #     `WORK_ORDER_ALREADY_CLOSED` 가 올라오고 아래 UPDATE 는 발행되지 않는다
            #     (write_tx 가 커밋 없이 끝나거나, UnitOfWork 안이면 바깥이 롤백한다).
            entity = self._work_order(locked)
            mutate(entity)

            # (4) 통짜 UPDATE. **식별자를 뺀 저장 컬럼 전부**를 적는다 — 빠진 컬럼은
            #     지워지는 게 아니라 갱신이 조용히 유실된다. 그 집합은 산문이 아니라
            #     tests/unit/test_orm_conventions.py 의
            #     `test_whole_row_update_names_every_column_but_the_identifier` 가 잰다.
            #
            #     통짜로 되쓰면서도 다른 경로의 쓰기를 되감지 않는 근거는 (1)의
            #     `FOR UPDATE` 다 — 그 행을 잡은 뒤 커밋까지 다른 트랜잭션의 쓰기는
            #     대기하므로, (2)에서 읽은 값이 여기서 낡아 있을 수 없다.
            #     (그 직렬화 자체를 재는 것이 test_w11·test_w12.)
            #
            #     NOTE 시각 셋은 **엔티티 값이 아니라 DB 시계**다(clock 규약 §6 (b)(c)).
            #     `completed_at`/`canceled_at` 은 `_stamp` 가 "엔티티가 채웠나" 만 읽어
            #     `func.now()` 로 옮기고, `updated_at` 은 항상 `func.now()` 다.
            #     `created_at` 은 (2)에서 복원한 저장값을 그대로 되쓴다 — 값이 안 바뀐다.
            row = (
                session.execute(
                    update(work_orders)
                    .where(work_orders.c.id == work_order_id)
                    .values(
                        store_id=entity.store_id,
                        installer_name=entity.installer_name,
                        installer_phone=entity.installer_phone,
                        scheduled_date=entity.scheduled_date,
                        status=entity.status.value,
                        note=entity.note,
                        completed_at=self._stamp(locked["completed_at"], entity.completed_at),
                        canceled_at=self._stamp(locked["canceled_at"], entity.canceled_at),
                        created_at=entity.created_at,
                        updated_at=func.now(),
                    )
                    .returning(*work_orders.c)
                )
                .mappings()
                .first()
            )
            # (4-1) 오늘은 도달 불가다 — (1)의 락 술어와 (4)의 UPDATE 술어가 `id` 로 같아서
            #     잠긴 행은 반드시 갱신된다. 그래도 막는 이유는 (5)의 `_work_order(None)` 이
            #     TypeError 로 터져 타입 있는 404 가 무번역 500 으로 열화하는 것을 원치
            #     않기 때문이다(Store·Hub 선례).
            if row is None:
                raise AppException(OpsErrorCode.WORK_ORDER_NOT_FOUND)
        # (5) 갱신된 행으로 재구성해 반환. 저장값 그대로다.
        return self._work_order(row)
