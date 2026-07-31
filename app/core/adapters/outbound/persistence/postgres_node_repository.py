"""NodeRepository 포트의 Postgres 구현 어댑터."""

from __future__ import annotations

from datetime import datetime
from typing import Callable, Optional
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import RowMapping
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.common.error import AppException, DeviceErrorCode
from app.core.adapters.outbound.persistence.device_row_converters import (
    to_displayed_node,
    to_node,
)
from app.core.adapters.outbound.persistence.orm.device import (
    AirconRow,
    HubRow,
    NodeRow,
)
from app.core.adapters.outbound.persistence.write_tx import write_tx
from app.core.ports.repositories.node_repository import NodeRepository
from app.core.ports.repositories.store_scope import UNSET, Unset
from app.core.domain.models.device.enums.device_status import DeviceStatus
from app.core.domain.models.device.enums.node_type import NodeType
from app.core.domain.models.device.node import Node
from app.core.domain.services.device.offline_status_service import OfflineStatusService


class PostgresNodeRepository(NodeRepository):
    """엔진 대신 container 소유의 단일 `sessionmaker`를 주입받는다(auth 저장소와 동형).

    메서드 하나 = `Session` 하나(open → commit/rollback → close) — 구 "메서드=
    트랜잭션"(`engine.begin()`/`engine.connect()`) 경계를 그대로 보존한다. 쓰기
    메서드는 `write_tx()`(persistence/write_tx.py)로 열어 정상 종료 시 커밋하고,
    읽기 메서드는 `session_factory()`를 직접 열어 커밋 없이 `with` 종료 시
    Session.close()의 암묵적 rollback으로 닫힌다 — 메서드가 어느 헬퍼를 쓰는지가
    곧 그 메서드의 읽기/쓰기 구분이다.
    순수 CRUD·단건 SELECT는 SQLAlchemy Core `select()`/`insert()`/`update()`
    표현식(ORM 엔티티 `__table__`)으로 수행한다. upsert는 Postgres dialect
    `pg_insert().on_conflict_do_update()` 표현식으로 수행한다 — raw `text()`는 없다.
    예외는 `update`(U 슬롯)와 `claim_slot`(원자) 둘로, 둘 다 대상 행을 먼저 잠근 뒤
    같은 `write_tx` 안에서 후속 문장을 발행한다.

    `HubRow.__table__`·`AirconRow.__table__`을 **읽기용으로만** 쓴다 — `find_all` 의 매장
    경계 조인과 `claim_slot` 의 경계 술어(hubs 조인 + 그 에어컨의 매장)다. 두 테이블에
    쓰는 문장은 여기 없다. ORM 테이블은 독립성 계약 노드가 아니므로 교차가 아니다 —
    저장소끼리는 여전히 서로 모른다.

    허브 임계(`hub_offline_threshold_seconds`)는 받지 않는다 — 여기서 세우는 엔티티는
    Node 뿐이라 `offline_threshold_seconds` 하나만 쓴다. 안 쓰는 인자를 계속 받으면
    조립기가 그걸 넘기다 TypeError 로 터진다(PostgresStoreRepository 선례).
    """

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        offline_threshold_seconds: int = OfflineStatusService.NODE_OFFLINE_THRESHOLD_SECONDS,
    ):
        self.session_factory = session_factory
        # 오프라인 판정 임계 — 운영 튜닝용 주입값(기본값·판정 규칙은 도메인
        # OfflineStatusService 소유). 노드=센서 리포트 주기.
        self.offline_threshold_seconds = offline_threshold_seconds

    # ------------------------------------------------------------------ #
    # Helpers                                                              #
    # ------------------------------------------------------------------ #

    def _node(self, row: RowMapping) -> Node:
        """정본 복원 — `status` 는 저장값 그대로. U 슬롯이 쓸 자리다.

        표시 판정을 여기에 담으면 `uq_nodes_active_aircon_type`(술어
        `status in ('ONLINE','PROVISIONING')`)이 무력해진다 — 통짜 UPDATE 로 굳은
        `OFFLINE` 은 부분 유니크에서 빠져 같은 슬롯에 노드 둘이 앉는다.
        """
        return to_node(row)

    def _displayed_node(self, row: RowMapping) -> Node:
        """표시용 사본 — lazy 오프라인 판정을 `status` 에 담는다. **읽기 전용.**

        `find_all` 의 결과가 DTO 없이 그대로 응답 본문이 된다
        (`GET /stores/{id}/nodes/unassigned`). 표시 갈래를 조회 포트로 옮기는 것은
        별건이다.
        """
        return to_displayed_node(row, self.offline_threshold_seconds)

    @staticmethod
    def _store_of_aircon(aircon_id: UUID):
        """그 에어컨의 매장 — `claim_slot` 경계 술어의 오른쪽 항.

        에어컨이 없으면 NULL 이 되고, `hubs.store_id = NULL` 은 어떤 행에도 안 맞는다 —
        "에어컨이 사라졌다"가 별도 분기 없이 거절로 접힌다.
        """
        aircons = AirconRow.__table__
        return select(aircons.c.store_id).where(aircons.c.id == aircon_id).scalar_subquery()

    @classmethod
    def _hub_is_in_the_aircons_store(cls, aircon_id: UUID):
        """쓰는 문장의 WHERE 에 넣는 경계 술어 — "이 노드의 허브가 그 에어컨의 매장 소속인가".

        `nodes` 에 `store_id` 컬럼이 없어 상관 서브쿼리(EXISTS)로 hubs 를 건다. 읽고
        비교하는 것이 아니라 **쓰는 문장이 스스로 묻는다** — 못 찾는 것이 곧 거절이다.
        """
        hubs = HubRow.__table__
        nodes = NodeRow.__table__
        return (
            select(hubs.c.id)
            .where(hubs.c.id == nodes.c.hub_id, hubs.c.store_id == cls._store_of_aircon(aircon_id))
            .exists()
        )

    # ------------------------------------------------------------------ #
    # 원자                                                                 #
    # ------------------------------------------------------------------ #

    def announce(self, node: Node) -> Node:
        # 허브 announce와 동일 — 상태 전이(리포트 수신 = ONLINE)는 도메인이 결정하고,
        # 저장소는 엔티티가 들고 온 status를 반영만 한다(리터럴 'ONLINE' 매장 제거).
        # `id` 는 엔티티 값(`uuid7()`) — 전에는 여기만 DB `gen_random_uuid()`(uuid4)였다.
        # `node_type` 도 이제 `NodeType` 이다 — 전에는 펌웨어 원시 `str` 이 그대로 왔다.
        # 시각 셋은 엔티티 값이 아니라 `now()` 다 — 포트 docstring 의 ⚠️ 참조(§6 판정).
        nodes = NodeRow.__table__
        stmt = pg_insert(nodes).values(
            id=node.id,
            hub_id=node.hub_id,
            mac_address=node.mac_address,
            node_type=node.node_type,
            firmware_version=node.firmware_version,
            status=node.status,
            last_seen_at=func.now(),
            created_at=func.now(),
            updated_at=func.now(),
        )
        # ⚠️ 여기에 엔티티 필드를 더 넣지 마라. `aircon_id`(페어링)·`install_location`·
        #    `setpoint_offset`·`name`·`created_at` 은 운영자가 정한 값이라
        #    하트비트가 덮으면 **페어링이 풀리고 설치 정보가 지워진다.**
        stmt = stmt.on_conflict_do_update(
            index_elements=[nodes.c.mac_address],
            set_={
                "hub_id": stmt.excluded.hub_id,
                "node_type": stmt.excluded.node_type,
                "firmware_version": stmt.excluded.firmware_version,
                "status": stmt.excluded.status,
                "last_seen_at": func.now(),
                "updated_at": func.now(),
            },
        ).returning(*nodes.c)
        with write_tx(self.session_factory) as session:
            row = session.execute(stmt).mappings().first()
        # 저장값 그대로 복원한다. 표시 판정을 태워도 결과가 같다 — 방금 `last_seen_at`을
        # `now()`로 썼으므로 임계 안이다. 같은 값이면 담지 않는 쪽을 고른다.
        return self._node(row)

    def claim_slot(self, node_id: UUID, *, aircon_id: UUID, now: datetime) -> Node:
        """슬롯 점유 — 선점자 축출 + 신규 점유를 한 트랜잭션으로, 경계 술어를 쓰는 문장 안에.

        (1) **hubs 행을 먼저 `FOR SHARE` 로 잡고 경계를 같은 술어로 확인한다.** 이 원자는
            hubs 를 안 바꾸므로 필요한 것은 "소속이 내 밑에서 안 바뀐다"뿐이다 —
            `FOR UPDATE` 로 잡으면 같은 허브의 동시 페어링끼리도 줄을 선다. 잠그는
            순서(hubs → nodes)는 `HubRepository.release` 와 같다. 반대로 두면 데드락이다.
            여기서 0행이면 그대로 끝난다(NODE_NOT_IN_STORE) — 잠그기 전에는 아래 어떤
            문장도 발행되지 않는다.
        (2) 선점자 축출. 구 `unpair_slot`(조회 → `update_node_aircon(existing, None)`)이
            **한 문장**이 됐다. 그 둘 사이가 TOCTOU 창이었다.
        (3) 신규 점유. 구 `update_node_aircon(node_id, aircon_id)` 와 같은 문장이고
            바뀐 것은 WHERE 에 경계 술어가 함께 걸린 것 하나다 — 읽기만 술어로 좁히고
            쓰기를 놓치는 것이 2026-07-31 WorkOrder 전환의 실제 사고였다(설계문서 "🔧 함정").

        왜 (1)의 락이 있어야 술어가 실제로 닫히는지는 포트 docstring 에 두 방향의 결말로
        적어 뒀다 — 술어만 있으면 release 와 겹친 트랜잭션이 옛 소속을 읽고 통과한다.
        """
        nodes = NodeRow.__table__
        hubs = HubRow.__table__
        try:
            with write_tx(self.session_factory) as session:
                # (1) 경계 술어를 락 술어에 함께 건다. 슬롯 타입은 잠근 노드 자신이 정한다 —
                #     요청이 준 node_type 을 믿지 않는다.
                locked = (
                    session.execute(
                        select(nodes.c.node_type)
                        .select_from(hubs.join(nodes, nodes.c.hub_id == hubs.c.id))
                        .where(
                            nodes.c.id == node_id,
                            hubs.c.store_id == self._store_of_aircon(aircon_id),
                        )
                        .with_for_update(read=True, of=hubs)
                    )
                    .mappings()
                    .one_or_none()
                )
                if locked is None:
                    raise AppException(DeviceErrorCode.NODE_NOT_IN_STORE)

                # (2) 같은 타입 슬롯의 선점자를 비운다. `id != :node_id` 는 같은 에어컨으로의
                #     재페어링(멱등)이 자기 자신을 풀었다 다시 무는 것을 막는다.
                #     구 `find_node_by_aircon_and_type` 은 `.first()` 라 선점자가 여럿이면
                #     하나만 풀었다 — 이 문장은 전부 푼다(부분 유니크 밖의 OFFLINE 행까지).
                #     오늘 `nodes.status='OFFLINE'` 을 쓰는 코드가 0건이라 도달 경로는 없다.
                session.execute(
                    update(nodes)
                    .where(
                        nodes.c.aircon_id == aircon_id,
                        nodes.c.node_type == locked["node_type"],
                        nodes.c.id != node_id,
                    )
                    .values(aircon_id=None, updated_at=func.now())
                )

                # (3) 신규 점유. 경계 술어가 **이 UPDATE 의 WHERE 안**에 있다.
                row = (
                    session.execute(
                        update(nodes)
                        .where(nodes.c.id == node_id, self._hub_is_in_the_aircons_store(aircon_id))
                        .values(aircon_id=aircon_id, updated_at=func.now())
                        .returning(*nodes.c)
                    )
                    .mappings()
                    .first()
                )
                # (3-1) 오늘은 도달 불가다 — (1)이 hubs 행을 잡은 뒤라 그 소속이 이 문장
                #     밑에서 바뀔 수 없다. 그래도 막는 이유는 (1)과 (3) 중 한쪽 술어만
                #     손대는 것이 실제로 일어나는 변경이기 때문이다. 그 순간 여기가 0행이
                #     되고, 방어가 없으면 `to_node(None)` 이 TypeError 로 터져 타입 있는
                #     4xx 가 무번역 500 으로 열화한다.
                if row is None:
                    raise AppException(DeviceErrorCode.NODE_NOT_IN_STORE)
        except IntegrityError as exc:
            # 격자 G-2: `uq_nodes_active_aircon_type`(에어컨당 살아있는 노드는 타입별 1개)
            # 위반을 안 잡아 500 이 나가고 있었다. 정상 경로는 usecase 가 `unpair_slot` 으로
            # 슬롯을 먼저 비우지만, 그 조회와 이 UPDATE 사이에 다른 요청이 끼면(TOCTOU)
            # 둘 다 붙어 제약이 걸린다 — 경쟁을 막는 것은 DB 이고, 여기서는 그 사실을
            # 도메인 실패로 번역만 한다.
            #
            # 덧붙임(원자 흡수, 2026-07-31): 위 "그 조회와 이 UPDATE 사이"가 (2)와 (3)로
            # 한 트랜잭션에 들어왔다. 그래서 이 번역이 도달하는 경로는 이제 **다른 세션의
            # 페어링과 겹칠 때**뿐이다 — 창은 좁아졌고 번역은 그대로 필요하다.
            if "uq_nodes_active_aircon_type" in str(exc.orig):
                raise AppException(DeviceErrorCode.AIRCON_NODE_SLOT_TAKEN) from exc
            raise
        # 갱신된 행으로 재구성해 반환. 저장값 그대로다 — 쓰기 응답에 표시 판정을 담으면
        # "방금 저장한 것"과 "화면에 보이는 것"이 갈린다.
        return self._node(row)

    # ------------------------------------------------------------------ #
    # R                                                                    #
    # ------------------------------------------------------------------ #

    def find(self, node_id: UUID) -> Optional[Node]:
        nodes = NodeRow.__table__
        with self.session_factory() as session:
            # `.first()` 가 아니라 `.one_or_none()` — 이 슬롯은 "단건"을 반환형(`| None`)으로
            # 주장하고, 그 주장을 지지하는 것은 PK 유일성뿐이다.
            row = session.execute(select(nodes).where(nodes.c.id == node_id)).mappings().one_or_none()
        if row is None:
            return None
        # 저장값 그대로 — 이 결과가 페어링·작업서 검증의 판정 입력이다.
        return self._node(row)

    def find_by(self, *, mac_address: str) -> Optional[Node]:
        nodes = NodeRow.__table__
        with self.session_factory() as session:
            # `.one_or_none()` — `uq_nodes_mac_address`(조건 없는 전면 유니크, NOT NULL
            # 컬럼)가 단건을 보장한다. 그 보장이 무너지는 날 `.first()` 는 두 행 중
            # 아무거나 조용히 돌려주고, 반환형의 `| None` 이 거짓말이 된다.
            row = (
                session.execute(select(nodes).where(nodes.c.mac_address == mac_address))
                .mappings()
                .one_or_none()
            )
        if row is None:
            return None
        # 저장값 그대로 — 허브 `find_by` 와 달리 이 슬롯에는 표시 소비자가 없다.
        return self._node(row)

    def find_all(
        self,
        *,
        store_id: UUID,
        hub_id: UUID | Unset = UNSET,
        aircon_id: UUID | None | Unset = UNSET,
        node_type: NodeType | Unset = UNSET,
    ) -> list[Node]:
        # 노드는 hub 경유로 store에 묶이므로 JOIN hubs로 매장 경계를 확인.
        nodes = NodeRow.__table__
        hubs = HubRow.__table__
        # 경계는 술어 하나로 항상 걸린다 — 선택 필터와 달리 `UNSET` arm 이 없다.
        criteria = [hubs.c.store_id == store_id]
        # `UNSET` 은 "술어를 안 건다", `None` 은 SQL NULL(= 미배정 풀)이다. 둘을 한 값으로
        # 합치면 이 세 줄 중 하나가 반드시 틀린다(store_scope.py).
        if aircon_id is not UNSET:
            criteria.append(
                nodes.c.aircon_id.is_(None) if aircon_id is None else nodes.c.aircon_id == aircon_id
            )
        if hub_id is not UNSET:
            criteria.append(nodes.c.hub_id == hub_id)
        if node_type is not UNSET:
            criteria.append(nodes.c.node_type == node_type)
        with self.session_factory() as session:
            rows = (
                session.execute(
                    select(nodes)
                    .select_from(nodes.join(hubs, hubs.c.id == nodes.c.hub_id))
                    .where(*criteria)
                    .order_by(nodes.c.created_at)
                )
                .mappings()
                .all()
            )
        # 표시 변환 — 이 목록이 DTO 없이 그대로 응답 본문이 된다.
        return [self._displayed_node(r) for r in rows]

    # ------------------------------------------------------------------ #
    # U                                                                    #
    # ------------------------------------------------------------------ #

    def update(self, node_id: UUID, mutate: Callable[[Node], None]) -> Node:
        nodes = NodeRow.__table__
        with write_tx(self.session_factory) as session:
            # (1) 대상 행을 잠근다. 매장 경계 arm 은 없다 — `nodes` 에 컬럼이 없고,
            #     경계를 포트가 질지는 미해결 ③ 이다(포트 docstring).
            locked = (
                session.execute(select(nodes).where(nodes.c.id == node_id).with_for_update())
                .mappings()
                .one_or_none()
            )
            if locked is None:
                raise AppException(DeviceErrorCode.NODE_NOT_FOUND)

            # (2) 잠근 행 → 엔티티 복원. 저장값 그대로 — 표시 판정을 태우면 굳은
            #     `OFFLINE` 이 (4)의 통짜 UPDATE 로 `nodes.status` 에 저장되고,
            #     `uq_nodes_active_aircon_type` 에서 빠져 한 슬롯에 노드 둘이 앉는다.
            entity = self._node(locked)
            # (3) 호출자가 준 콜백. 예외를 내면 아래 UPDATE는 발행되지 않고 write_tx가
            #     커밋 없이 끝나 롤백된다 — 해제의 "이 에어컨에 물려 있나" 판정이 이
            #     자리를 쓴다(구 흐름의 find→update TOCTOU 창이 여기서 사라졌다).
            mutate(entity)

            # (4) 통짜 UPDATE. nodes 컬럼 14개 중 식별자를 뺀 13개를 전부 적는다.
            #     여기서 빠진 컬럼은 지워지는 게 아니라 **갱신이 조용히 유실**된다
            #     (복원은 하고 mutate 도 먹었는데 되쓰지 않으므로). 세 집합(테이블 컬럼 ·
            #     엔티티 필드 · 아래 `.values()` 키)이 어긋나는 순간은
            #     tests/unit/test_orm_conventions.py 의 드리프트 래칫이 잡는다(그 래칫은
            #     **키만** 읽는다 — 값 표현식은 안 본다).
            #
            #     ⚠️ `updated_at` 만 엔티티 값이 아니라 **DB 시계**(`func.now()`)다.
            #     같은 컬럼을 리포트 경로(`announce`)가 `now()` 로 찍고 있고
            #     `nodes.updated_at` 은 DTO 없이 그대로 나가는 wire 값이라, 여기서 앱
            #     시계를 쓰면 **한 컬럼이 두 시계로 갈린다**. 구 `update_node_aircon` 도
            #     `updated_at=func.now()` 였다 — 이 슬롯화는 그 값을 안 건드린다.
            row = (
                session.execute(
                    update(nodes)
                    .where(nodes.c.id == node_id)
                    .values(
                        aircon_id=entity.aircon_id,
                        hub_id=entity.hub_id,
                        name=entity.name,
                        mac_address=entity.mac_address,
                        node_type=entity.node_type.value,
                        firmware_version=entity.firmware_version,
                        install_location=entity.install_location,
                        install_note=entity.install_note,
                        setpoint_offset=entity.setpoint_offset,
                        status=entity.status.value,
                        last_seen_at=entity.last_seen_at,
                        created_at=entity.created_at,
                        updated_at=func.now(),
                    )
                    .returning(*nodes.c)
                )
                .mappings()
                .first()
            )
            # (4-1) 오늘은 도달 불가다 — (1)의 락 술어와 (4)의 UPDATE 술어가 같은 `id` 라
            #     락이 잡힌 행은 반드시 갱신된다. 그래도 막는 이유는 두 술어 중 한쪽만
            #     손대는 것(예: 경계 arm 추가)이 실제로 일어나는 변경이기 때문이다.
            #     그 순간 여기가 0행이 되고, 방어가 없으면 (5)의 `to_node(None)` 이
            #     TypeError 로 터져 타입 있는 404 가 무번역 500 으로 열화한다.
            if row is None:
                raise AppException(DeviceErrorCode.NODE_NOT_FOUND)
        # (5) 갱신된 행으로 재구성해 반환. 저장값 그대로다.
        return self._node(row)
