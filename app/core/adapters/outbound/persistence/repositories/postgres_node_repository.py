"""adapters/outbound · PostgresRepository — `NodeRepository` 포트의 Postgres 구현."""

from __future__ import annotations

from datetime import datetime
from typing import Callable, Optional, Sequence
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import RowMapping
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.common.error import AppException, DeviceErrorCode
from app.core.adapters.outbound.persistence.support.device_row_converters import (
    to_displayed_node,
    to_node,
)
from app.core.adapters.outbound.persistence.orm.device import (
    AirconRow,
    DeviceRow,
    HubRow,
    NodeRow,
)
from app.core.adapters.outbound.persistence.orm.store import StoreRow
from app.core.adapters.outbound.persistence.write_tx import write_tx
from app.core.ports.contracts.hub_whitelist import NodeAttachFacts, NodeMacView, NodeUnplacement
from app.core.ports.repositories.node_repository import NodeRepository
from app.core.ports.repositories.store_scope import UNSET, Unset
from app.core.domain.models.device.device import is_retired_state
from app.core.domain.models.device.enums.node_type import NodeType
from app.core.domain.models.device.node import Node


class PostgresNodeRepository(NodeRepository):
    """메서드 하나 = `Session` 하나(open → commit/rollback → close).

    **여러 문장을 한 `write_tx` 안에서 발행하는 슬롯은 둘뿐이다** — `update`(U)와
    `claim_slot`(원자). 둘 다 대상 행을 먼저 잠근 뒤 후속 문장을 낸다. `unpair_all` 은
    그쪽이 아니다: 잠그지 않는 UPDATE 한 문장이고, 그래도 되는 근거는 그 슬롯
    docstring 에 있다(`Node.unpair` 에 판정이 없다 · 부르는 쪽이 허브 행을 이미 잠갔다).
    """

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        offline_threshold_seconds: int = Node.OFFLINE_THRESHOLD_SECONDS,
    ):
        # 쓰기는 write_tx(session_factory) 로 열어 커밋하고, 읽기는 session_factory() 를
        # 직접 연다 — 어느 헬퍼를 쓰는지가 곧 그 메서드의 읽기/쓰기 구분이다.
        self.session_factory = session_factory
        # 오프라인 표시 판정의 임계. 기본값·판정 규칙 자체는 `Node` 엔티티가 진다 —
        # 여기서 세우는 엔티티는 `Node` 뿐이라 허브 임계는 안 받는다.
        self.offline_threshold_seconds = offline_threshold_seconds

    # ------------------------------------------------------------------ #
    # Helpers                                                              #
    # ------------------------------------------------------------------ #

    def _node(self, row: RowMapping) -> Node:
        """정본 복원 — `status` 는 저장값 그대로. U 슬롯이 쓸 자리다.

        표시 판정을 여기에 담으면 `uq_nodes_active_aircon_type`(술어
        `status in ('ONLINE','PROVISIONING')`)이 무력해진다 — 통짜 UPDATE 로 굳은
        `OFFLINE` 은 부분 유니크에서 빠져 같은 슬롯에 노드 둘이 저장된다.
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

    def announce(self, node: Node) -> Optional[Node]:
        # 허브 announce와 동일 — 상태 전이(리포트 수신 = ONLINE)는 도메인이 결정하고,
        # 저장소는 엔티티가 들고 온 status를 반영만 한다.
        # `id` 는 엔티티 값(`uuid7()`)이고 `node_type` 은 `NodeType` 이다 — 저장소가
        # 식별자를 만들지 않고, 펌웨어 원시값의 어휘 검증도 엔티티 팩토리가 이미 걸었다.
        # 시각 셋은 엔티티 값이 아니라 `now()` 다 — 포트 docstring 의 NOTE 참조(§6 판정).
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
        # NOTE 여기에 엔티티 필드를 더 넣지 마라. `aircon_id`(페어링)·`install_location`·
        #    `setpoint_offset`·`name`·`created_at` 은 운영자가 정한 값이라
        #    하트비트가 덮으면 **페어링이 풀리고 설치 정보가 지워진다.**
        #
        # `WHERE nodes.hub_id = EXCLUDED.hub_id` — 충돌한 기존 행의 허브가 다르면 이
        # WHERE 가 안 맞아 UPDATE 가 발행되지 않고(INSERT 도 이미 막힘 — mac_address 가
        # 있으므로) `RETURNING` 이 0행이 된다. 새 MAC 의 최초 INSERT 는 이 WHERE 의
        # 영향을 안 받아(DO UPDATE 쪽에만 걸린다) 옛 펌웨어 호환 경로는 그대로다.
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
            where=(nodes.c.hub_id == stmt.excluded.hub_id),
        ).returning(*nodes.c)
        with write_tx(self.session_factory) as session:
            row = session.execute(stmt).mappings().first()
        if row is None:
            # 다른 허브가 이미 이 MAC 의 주인이다 — 무소속(hub_id IS NULL, 관리자가
            # 뗀 노드)이어도 지금 보고한 hub_id 와 다르므로 여기 온다. 소속을 안
            # 바꿨다. 번역은 호출부(`DeviceAssignmentService.upsert_hub_and_node`)의 몫이다.
            return None
        # 저장값 그대로 복원한다. 표시 판정을 태워도 결과가 같다 — 방금 `last_seen_at`을
        # `now()`로 썼으므로 임계 안이다. 같은 값이면 담지 않는 쪽을 고른다.
        return self._node(row)

    def announce_many(self, nodes: list[Node]) -> dict[str, Node]:
        if not nodes:
            return {}
        nodes_table = NodeRow.__table__
        # 칸마다 `announce` 와 같다 — 넣는 값 · 고치는 칸 · 소속 조건.
        # NOTE 고치는 칸을 늘리지 마라. 이유는 `announce` 의 NOTE 와 같다.
        stmt = pg_insert(nodes_table).values(
            [
                {
                    "id": node.id,
                    "hub_id": node.hub_id,
                    "mac_address": node.mac_address,
                    "node_type": node.node_type,
                    "firmware_version": node.firmware_version,
                    "status": node.status,
                    "last_seen_at": func.now(),
                    "created_at": func.now(),
                    "updated_at": func.now(),
                }
                for node in nodes
            ]
        )
        # 다른 허브 소속이면 WHERE 가 안 맞아 그 행은 RETURNING 에 안 나온다(`announce` 의 None).
        stmt = stmt.on_conflict_do_update(
            index_elements=[nodes_table.c.mac_address],
            set_={
                "hub_id": stmt.excluded.hub_id,
                "node_type": stmt.excluded.node_type,
                "firmware_version": stmt.excluded.firmware_version,
                "status": stmt.excluded.status,
                "last_seen_at": func.now(),
                "updated_at": func.now(),
            },
            where=(nodes_table.c.hub_id == stmt.excluded.hub_id),
        ).returning(*nodes_table.c)
        with write_tx(self.session_factory) as session:
            rows = session.execute(stmt).mappings().all()
        return {row["mac_address"]: self._node(row) for row in rows}

    def list_member_macs(self, hub_id: UUID) -> tuple[NodeMacView, ...]:
        """이 허브 밑의 노드 전체 — MAC 과 폐기 여부(대장 조인). **판정하지 않는다.**

        폐기 제외는 `HubWhitelistService.addresses_of` 한 곳에서만 한다 — 여기서는
        `devices.retired_at` 을 조인해 `retired` 필드만 채우고 거르지 않는다.

        읽을 때 `.upper()` 로 다시 접지 않는다 — `nodes.mac_address` 에 쓰는 자리는
        `attach`(canonical 을 쓴다)와 `announce`(펌웨어 원문을 `MacAddress` 로
        정규화한 뒤 저장) 둘뿐이라 저장값이 이미 canonical 대문자다. 읽을 때 또 접으면
        정규화가 깨진 행(소문자 저장)이 있어도 조용히 가려진다.
        """
        nodes = NodeRow.__table__
        devices = DeviceRow.__table__
        with self.session_factory() as session:
            rows = session.execute(
                select(nodes.c.mac_address, devices.c.retired_at)
                .select_from(nodes.join(devices, devices.c.mac_address == nodes.c.mac_address))
                .where(nodes.c.hub_id == hub_id)
            ).all()
        return tuple(
            NodeMacView(mac_address=mac, retired=is_retired_state(retired_at)) for mac, retired_at in rows
        )

    def attach(
        self,
        *,
        store_id: UUID,
        hub_id: UUID,
        mac_address: str,
        decide: Callable[[NodeAttachFacts], Node],
    ) -> Node:
        """관리자가 노드를 이 허브 밑에 배치한다 — 판정은 콜백에 맡기는 원자.

        순서(포트 docstring): 대상 MAC 의 기존 `nodes.hub_id` 를 **잠금 없이** 엿본다
        (어느 허브(들)를 잠글지 결정하려는 것뿐이다) → target `hub_id`(와 다르면 그
        엿본 다른 허브도 함께) `id` 오름차순 `FOR NO KEY UPDATE`(target 이 `store_id` 까지
        안 맞으면 `HUB_NOT_FOUND`) → 그 MAC 의 `devices` 행 `FOR SHARE`(재판정) → 그
        MAC 의 `nodes` 행 `FOR UPDATE`(있으면, 이때 실제 소속을 다시 확인 — 엿본
        값과 다르면 `NODE_PLACEMENT_CONFLICT`) → 이 허브 밑 멤버 전체(대장 조인,
        폐기 포함) → `decide(facts)` → **`decide` 가 기존 행을 그대로 돌려줬으면(멱등)
        아무것도 안 쓴다** → **같은 `id` 인데 `hub_id` 가 바뀌었으면(이동) `UPDATE`**
        → 그 외(신규)엔 `INSERT … ON CONFLICT (mac_address) DO NOTHING`, 0행이면
        `NODE_PLACEMENT_CONFLICT`.

        **멱등/이동 판정은 반환된 `Node` 의 `id`(와 `hub_id`)로 잰다.** `decide` 가
        `facts.existing` 을 그대로(같은 `id`, 같은 `hub_id`) 돌려주면 멱등이라 되쓸
        것이 없다. 같은 `id` 인데 `hub_id` 가 다르면 같은 노드를 다른 허브로 옮긴
        것이다(이동). 새로 배치될 때만 `Node.place` 가 새 `id` 를 만들어 오므로,
        `existing` 이 있을 때 `id` 가 다르면 그 자체로 모순(`decide` 가 예외로 막는다).

        **같은 매장 안의 이동을 지원한다** — 대상이 다른 허브에 있으면 그 다른
        허브도 함께 잠그고(아래 락 순서) 그 `store_id` 를
        `NodeAttachFacts.existing_hub_store_id` 에 실어 넘긴다. `decide` 가 옮기기로
        하면(같은 `id`, 다른 `hub_id`) `UPDATE` 한 문장으로 `hub_id` 만 바꾼다 —
        행·이력(FK 들)·에어컨 페어링은 그대로다.

        **락 순서 — 두 허브를 id 오름차순으로.** 대상 MAC 이 이미 다른 허브에 있을
        수 있어 이 원자는 허브를 한 개 또는 두 개 잠글 수 있다(target, 그리고 있다면
        기존 소유 허브). 두 개일 때 `id` 오름차순 한 문장(`WHERE id IN (...) ORDER BY
        id FOR NO KEY UPDATE`)에 실어 잠근다 — 서로 반대 방향으로 두 허브를 오가는
        동시 이동이 있어도 같은 순서로 잠가 교착이 안 생긴다. **"엿본" 값이 낡았을 수
        있다** — 그 사이 다른 트랜잭션이 같은 MAC 을 옮겼다면 실제 `hub_id` 가 엿본
        값과 달라질 수 있다. 그 실제 값이 우리가 잠근 허브 집합 밖이면
        `NODE_PLACEMENT_CONFLICT` 로 물러난다(재시도 가능).

        NOTE **허브 락은 `FOR UPDATE` 가 아니라 `FOR NO KEY UPDATE` 다.** 이 원자는
        허브 행을 안 바꾼다(읽기 경계일 뿐이다) — `FOR UPDATE`가 주는 배타성 중 "키
        컬럼도 못 바뀐다"는 보장까지는 필요 없다. `FOR KEY SHARE`(`announce` 가 FK
        `nodes.hub_id → hubs.id` 때문에 같은 허브 행에 거는 락)와 `FOR NO KEY UPDATE`
        는 서로 충돌하지 않는다(Postgres 락 호환표) — 이 락을 `FOR UPDATE` 로 두면
        같은 새 MAC 을 두고 이 원자와 `announce` 가 겹칠 때 AB-BA 교착이 난다: `announce`
        의 INSERT 는 이 허브 락을 기다리며 멈추기 직전에 이미 `mac_address` 유니크
        인덱스에 커밋 전 항목을 심어 두고, 그 상태에서 이 원자가 같은 MAC 으로 자기
        몫 INSERT 를 시도하면 그 항목 때문에 `announce` 의 트랜잭션 종료를 기다리게
        된다 — 서로가 서로를 기다리는 순환이다. 재현·회귀 방지는
        `TestAttachHubLockDoesNotDeadlockWithAnnounce` 가 결정적으로 잰다. `HubService.
        assign`/`unassign` 의 `FOR UPDATE` 와는 여전히 충돌하므로(`NO KEY UPDATE` ×
        `UPDATE` 는 충돌한다) 매장 이전과의 직렬화는 그대로다.

        **`devices` 행을 `FOR SHARE` 로 재잠근다.** `RegistryGateService.require_in_registry`
        가 이 원자보다 먼저, 잠금 없는 별도 트랜잭션에서 `retired_at` 을 읽는다 — 그
        판정과 이 원자의 락 획득 사이에 다른 트랜잭션이 같은 물건을 폐기하면
        (`RetireDeviceUsecase` 가 `devices` 행을 `FOR UPDATE` 로 잠근다) 이미 폐기된
        물건이 배치될 수 있는 창이 있었다. 여기서 재잠그고 `retired_at` 을
        `NodeAttachFacts.device_retired` 에 실어 넘긴다 — 거절 판정은 여전히
        `NodePlacementService.attach` 의 `decide` 콜백이 진다. `FOR SHARE` 는 폐기의
        `FOR UPDATE` 와 충돌해 줄을 세우지만, 서로 다른 MAC 을 배치하는 흔한 경로
        끼리는 충돌하지 않는다(SHARE × SHARE 는 양립).

        NOTE 노드 announce(새 MAC INSERT)는 한도 직렬화 밖이다 — 한도를 넘으면 발행이
        published=False 로 접힌다.
        """
        hubs = HubRow.__table__
        nodes = NodeRow.__table__
        devices = DeviceRow.__table__
        with write_tx(self.session_factory) as session:
            # 0. 잠금 없이 엿본다 — 이 MAC 이 이미 다른 허브에 있다면 그 허브도 함께
            #    잠가야 한다. 이 값은 아래에서 다시 확인한다(낡을 수 있다 — 위
            #    docstring 참조).
            peeked_hub_id = session.execute(
                select(nodes.c.hub_id).where(nodes.c.mac_address == mac_address)
            ).scalar_one_or_none()

            # target·(있다면) 기존 허브 둘 다 `id` 오름차순 한 문장으로 잠근다.
            # 호출부(usecase)가 이미 확인했어도, 그 확인과 이 락 사이에 허브가 다른
            # 매장으로 옮겨지는 경합을 이 재확인만 잡는다(`HubService.assign`/
            # `unassign` 도 같은 hubs 행을 FOR UPDATE 로 잠그므로 두 경로가 직렬화된다).
            # `key_share=True` → `FOR NO KEY UPDATE` — 이 원자는 허브 행을 안 바꾸므로
            # `FOR UPDATE` 의 "키도 못 바뀐다" 세기까지는 필요 없다. 그 세기였을 때는
            # 같은 새 MAC 의 `announce`(FK 때문에 `FOR KEY SHARE`)와 AB-BA 교착이
            # 났다 — 근거는 아래 락 순서 문단의 NOTE.
            lock_ids = sorted({hub_id} | ({peeked_hub_id} if peeked_hub_id is not None else set()))
            # `name` 도 같은 문장으로 함께 읽는다 — 잠그는 문장을 늘리지 않으려는
            # 것이다. 이 이름은 아래에서 다른 허브 충돌(409) detail 에만 쓰인다.
            hub_info_by_id = {
                row["id"]: (row["store_id"], row["name"])
                for row in session.execute(
                    select(hubs.c.id, hubs.c.store_id, hubs.c.name)
                    .where(hubs.c.id.in_(lock_ids))
                    .order_by(hubs.c.id)
                    .with_for_update(key_share=True)
                )
                .mappings()
                .all()
            }
            hub_store_by_id = {hub_id_: store_id_ for hub_id_, (store_id_, _name) in hub_info_by_id.items()}
            if hub_store_by_id.get(hub_id) != store_id:
                raise AppException(DeviceErrorCode.HUB_NOT_FOUND)

            # 게이트 통과 이후의 동시 폐기를 잡기 위한 재잠금·재판정. 대장에 아예
            # 없는 MAC(창고 밖)은 여기 안 걸린다 — 그 경우는 이미 `RegistryGateService` 가
            # DEVICE_NOT_REGISTERED 로 막았어야 하고, 그렇더라도 `retired_device_row
            # is None` 이면 대장 미등록으로 취급해 `device_retired=False` 를 넘긴다 —
            # 폐기 여부를 묻는 자리지 존재 여부를 다시 묻는 자리가 아니다.
            retired_device_row = session.execute(
                select(devices.c.retired_at)
                .where(devices.c.mac_address == mac_address)
                .with_for_update(read=True)
            ).first()
            device_retired = retired_device_row is not None and is_retired_state(retired_device_row[0])

            existing_row = (
                session.execute(select(nodes).where(nodes.c.mac_address == mac_address).with_for_update())
                .mappings()
                .one_or_none()
            )
            existing = self._node(existing_row) if existing_row is not None else None

            if (
                existing is not None
                and existing.hub_id is not None
                and existing.hub_id not in hub_store_by_id
            ):
                # 엿본 값이 낡았다 — 다른 트랜잭션이 그 사이 이 MAC 을 우리가 안 잠근
                # 허브로 옮겼다. 그 허브의 store_id 를 안전하게 알 수 없으니(잠근 적이
                # 없다) 물러난다 — 재시도하면 이번엔 정확한 허브를 엿본다. `hub_id`
                # 자체가 `None`(무소속)이면 잠글 다른 허브가 없으므로 이 갈래가 아니다.
                raise AppException(DeviceErrorCode.NODE_PLACEMENT_CONFLICT)
            existing_hub_store_id = hub_store_by_id.get(existing.hub_id) if existing is not None else None
            # 409 detail 이 실을 이름 둘 — 허브는 이미 잠갔으니 위 `hub_info_by_id` 에
            # 있고, 매장은 따로 한 번 더 읽는다(잠글 필요가 없어 락 문장엔 안 얹는다.
            # 이름은 판정 재료가 아니라 메시지 재료다).
            existing_hub_name = (
                hub_info_by_id[existing.hub_id][1]
                if existing is not None and existing.hub_id in hub_info_by_id
                else None
            )
            existing_store_name = None
            if existing_hub_store_id is not None:
                existing_store_name = session.execute(
                    select(StoreRow.__table__.c.name).where(StoreRow.__table__.c.id == existing_hub_store_id)
                ).scalar_one_or_none()

            member_rows = session.execute(
                select(nodes.c.mac_address, devices.c.retired_at)
                .select_from(nodes.join(devices, devices.c.mac_address == nodes.c.mac_address))
                .where(nodes.c.hub_id == hub_id)
            ).all()
            # `.upper()` 로 다시 안 접는다 — `list_member_macs` NOTE 와 같은 불변식
            # (저장값은 이미 canonical 대문자다).
            members = tuple(
                NodeMacView(mac_address=mac, retired=is_retired_state(retired_at))
                for mac, retired_at in member_rows
            )

            result = decide(
                NodeAttachFacts(
                    existing=existing,
                    members=members,
                    device_retired=device_retired,
                    existing_hub_store_id=existing_hub_store_id,
                    existing_hub_name=existing_hub_name,
                    existing_store_name=existing_store_name,
                )
            )

            if existing is not None and result.id == existing.id:
                if result.hub_id == existing.hub_id:
                    # 진짜 멱등 — 이미 이 허브 밑에 있고 아무것도 안 바뀐다.
                    return result
                # 이동 — 같은 행, 다른 허브. hub_id 만 바꾼다.
                move_stmt = (
                    update(nodes)
                    .where(nodes.c.id == result.id)
                    .values(hub_id=result.hub_id, updated_at=func.now())
                    .returning(*nodes.c)
                )
                moved_row = session.execute(move_stmt).mappings().first()
                return self._node(moved_row)

            stmt = (
                pg_insert(nodes)
                .values(
                    id=result.id,
                    hub_id=result.hub_id,
                    mac_address=result.mac_address,
                    node_type=result.node_type,
                    firmware_version=result.firmware_version,
                    status=result.status,
                    last_seen_at=result.last_seen_at,
                    created_at=func.now(),
                    updated_at=func.now(),
                )
                .on_conflict_do_nothing(index_elements=[nodes.c.mac_address])
                .returning(*nodes.c)
            )
            row = session.execute(stmt).mappings().first()
            if row is None:
                # 같은 MAC 을 다른 트랜잭션이 먼저 만들었다 — 이 트랜잭션은 경합에서
                # 졌다. `uq_nodes_mac_address` 가 막는 자리라 무번역 `IntegrityError`
                # 대신 `DO NOTHING` + 0행으로 받는다.
                raise AppException(DeviceErrorCode.NODE_PLACEMENT_CONFLICT)
        return self._node(row)

    def detach(
        self, *, store_id: UUID, hub_id: UUID, node_id: UUID, decide: Callable[[Node], Node]
    ) -> NodeUnplacement:
        """허브에서 뗀다 — 행은 남기고 `hub_id`·`aircon_id` 를 비우는 UPDATE 한 문장.

        순서: `hubs` 행 `id`·`store_id` 술어로 `FOR UPDATE`(0행이면 `HUB_NOT_FOUND`) →
        대상 `nodes` 행 `id`·`hub_id` 술어로 `FOR UPDATE`(0행이면 `NODE_NOT_CONNECTED`)
        → `decide(node)` → 그 결과로 UPDATE. 락 순서는 `claim_slot`(정본,
        aircons → hubs → nodes)의 부분열(hubs → nodes)이다.
        """
        hubs = HubRow.__table__
        nodes = NodeRow.__table__
        with write_tx(self.session_factory) as session:
            locked_hub = session.execute(
                select(hubs.c.id).where(hubs.c.id == hub_id, hubs.c.store_id == store_id).with_for_update()
            ).first()
            if locked_hub is None:
                raise AppException(DeviceErrorCode.HUB_NOT_FOUND)

            locked_row = (
                session.execute(
                    select(nodes).where(nodes.c.id == node_id, nodes.c.hub_id == hub_id).with_for_update()
                )
                .mappings()
                .one_or_none()
            )
            if locked_row is None:
                raise AppException(DeviceErrorCode.NODE_NOT_CONNECTED)
            node = self._node(locked_row)

            result = decide(node)
            session.execute(
                update(nodes)
                .where(nodes.c.id == node_id)
                .values(hub_id=result.hub_id, aircon_id=result.aircon_id, updated_at=func.now())
            )
        return NodeUnplacement(
            node_id=node.id, mac_address=node.mac_address, unpaired_aircon_id=node.aircon_id
        )

    def claim_slot(self, *, aircon_id: UUID, node_id: UUID, now: datetime) -> Node:
        """슬롯 점유 — 선점자 축출 + 신규 점유를 한 트랜잭션으로, 경계 술어를 쓰는 문장 안에.

        NOTE **이 레포의 락 순서는 `aircons → hubs → nodes` 다.** 이 원자가 셋을 다 만지는
        유일한 자리라 순서의 정본이 여기다. 나머지 경로는 이 순서의 부분열이다:
        `AirconRepository.delete` 가 aircons → nodes, `HubService.unassign` 가
        hubs → nodes. 뒤집는 경로를 하나라도 만들면 그 즉시 데드락이 열린다.

        (0) **aircons 행을 `FOR KEY SHARE` 로 먼저 잡는다.** (3-2)의
            `UPDATE nodes SET aircon_id=:a` 가 FK 때문에 어차피 그 락을 잡는다 — 이 문장이
            없으면 그 시점은 이미 nodes 를 쥔 뒤라 `delete`(aircons → nodes)와 정확히
            AB-BA 이고, Postgres 가 한쪽을 죽인다(2026-08-02 실측: `deadlock detected`
            → 500). 같은 모드를 앞으로 당기면 순서가 맞고, 동시 페어링끼리는 여전히
            안 막힌다(KEY SHARE × KEY SHARE 는 양립).
        (1) **hubs 행을 `FOR SHARE` 로 잡고 경계를 같은 술어로 확인한다.** 이 원자는
            hubs 를 안 바꾸므로 필요한 것은 "소속이 내 밑에서 안 바뀐다"뿐이다 —
            `FOR UPDATE` 로 잡으면 같은 허브의 동시 페어링끼리도 줄을 선다. hubs 가
            nodes 보다 앞인 것은 허브 해제(`HubService.unassign`)와 같다 — 그쪽은
            U 슬롯이 hubs 를 `FOR UPDATE` 로 잡은 뒤 `NodeRepository.unpair_all` 이
            nodes 를 쓴다. 반대로 두면 데드락이다.
            여기서 0행이면 그대로 끝난다(NODE_NOT_IN_STORE) — (0) 뒤로는 잠그기 전에
            아무 쓰기 문장도 발행되지 않는다.
        (2) 선점자 축출을 **한 문장**으로 한다. 조회와 해제로 가르면 그 둘 사이가
            TOCTOU 창이다.
        (3) 신규 점유. **판정은 `Node.pair_with` 가 진다** — 대상 노드 행을 `FOR UPDATE`
            로 잠그고 엔티티로 복원한 뒤 그 메서드에 묻는다. 여기가 `UPDATE … SET
            aircon_id=:a` 한 문장이면 `NODE_ALREADY_PAIRED`(이미 **다른** 에어컨에 물린
            노드는 거절)가 **아무 데서도 안 걸린다**: 그 판정을 하는
            `node_service.validate_for_pairing` 은 락 없는 별도 트랜잭션이고, 위 (1)의
            락은 `of=hubs` 라 노드 행을 안 잡아서 — 검증과 이 쓰기 사이에 그 노드의
            `aircon_id` 가 바뀌어도 그 문장은 안 보고 덮어쓴다. 매장 축에 대해 닫아 둔
            TOCTOU 와 같은 모양이 페어링 축에 남는 자리다.
            경계 술어는 잠그는 SELECT 와 쓰는 UPDATE **양쪽**에 있어야 한다 — 읽기만
            술어로 좁히고 쓰기를 놓치는 것이 이 레포에서 실제로 난 사고다
            (설계문서 "🔧 함정").

        NOTE **(3)의 되쓰기는 통짜가 아니다.** U 슬롯과 달리 `aircon_id`·`updated_at` 만
        적는다. 그 둘이 정확히 `Node.pair_with` 가 건드리는 필드라 "엔티티가 바꾼 것만
        되쓴다"가 성립하고, 통짜로 넓히면 하트비트(`announce`)가 쓰는 `status`·
        `last_seen_at`·`firmware_version` 을 이 트랜잭션이 읽은 시점 값으로 **되감는다**.
        (3)의 `FOR UPDATE` 가 그 사이 `announce` 를 막긴 하지만 — 실측: `ON CONFLICT DO
        UPDATE` 는 충돌 행의 락을 기다린다 — 막히는 것에 기대는 것보다 안 넓히는 쪽이 싸다.

        왜 (1)의 락이 있어야 술어가 실제로 닫히는지는 포트 docstring 에 두 방향의 결말로
        적어 뒀다 — 술어가 홀로 서면 해제와 겹친 트랜잭션이 옛 소속을 읽고 통과한다.

        **왜 이 원자가 `UnitOfWork` 로 안 접히나.** 접으려면 (1)을
        서비스가 표현할 수 있어야 하는데 그럴 슬롯이 없다. `HubRepository.find(store_id=…,
        hub_id=…)` 로는 부족하다 — 이유가 둘이다:
          · 락을 안 잡는다. 술어는 문장 시작 시점의 커밋된 값만 보므로, 겹친 해제가
            옛 소속을 읽고 통과한 뒤 커밋되는 창이 그대로 다시 열린다(위 포트
            docstring 의 두 방향 결말 중 한쪽이 깨진다).
          · **애초에 같은 트랜잭션이 아니다.** R 슬롯은 `write_tx` 가 아니라
            `session_factory()` 를 직접 열어서 `UnitOfWork` 의 주변 세션에 합류하지
            않는다(`write_tx.py` 의 "주변 트랜잭션에 합류한다" 절 — 합류는 `write_tx`
            를 거치는 쓰기 슬롯에서 일어난다).
        그래서 접는 대신 **(3)이 엔티티에 판정을 묻고**(위 `NODE_ALREADY_PAIRED`), 경계
        락은 원자 안에 남는다.
        허브 저장소의 어느 슬롯이 어느 쪽인지 재는 명령:
        `grep -HnE "session_factory|write_tx" app/core/adapters/outbound/persistence/repositories/postgres_hub_repository.py`

        Raises:
            AppException(DeviceErrorCode.NODE_ALREADY_PAIRED): 이미 **다른** 에어컨에
                물려 있으면. `Node.pair_with` 가 낸다(같은 에어컨 재페어링은 멱등이라
                통과한다). 이 예외가 나면 (2)의 축출도 함께 롤백된다.
        """
        nodes = NodeRow.__table__
        hubs = HubRow.__table__
        aircons = AirconRow.__table__
        try:
            with write_tx(self.session_factory) as session:
                # (0) **락 순서를 맞추는 문장이다: aircons → hubs → nodes.**
                #     이 트랜잭션은 (3-2)에서 `nodes.aircon_id = :a` 를 쓰고, 그 UPDATE 는
                #     FK 때문에 부모 aircons 행에 `FOR KEY SHARE` 를 잡아야 한다 — 즉
                #     이 문장이 없으면 **nodes 를 잡은 뒤에 aircons 를 잡는다.** 반대편
                #     `AirconRepository.delete` 는 aircons(`FOR UPDATE`) → nodes 순이라
                #     정확히 AB-BA 이고, 매장 하나에서 에어컨 삭제와 페어링이 겹치면
                #     Postgres 가 한쪽을 죽인다(`OperationalError: deadlock detected` →
                #     번역 없는 500). 그 락을 여기로 끌어올려 순서를 맞춘다.
                #
                #     `FOR KEY SHARE` 인 이유: (3-2)가 어차피 그것을 잡는다. 같은 모드를
                #     미리 잡으면 `delete` 의 `FOR UPDATE` 와는 충돌해 줄을 서고(원하는 것),
                #     동시 페어링끼리는 충돌하지 않는다(KEY SHARE × KEY SHARE 는 양립).
                #     `delete` 쪽을 뒤집는 선택지는 없다 — 그쪽은 락이 노드 해제보다
                #     **먼저**여야 FK 500 이 안 나고, 그 사실을 재는 그물이 이미 있다
                #     (`tests/integration/test_postgres_device_repositories_db.py`
                #      `::test_delete_wins_the_race_against_a_concurrent_pairing`).
                #
                #     0행이면 그대로 거절이다. 아래 경계 술어(`_store_of_aircon`)가
                #     에어컨이 없을 때 NULL 이 되어 어차피 아무 행에도 안 맞으므로 결과
                #     코드가 같다 — 여기서 앞당겨 끝낼 뿐이다.
                locked_aircon = session.execute(
                    select(aircons.c.id)
                    .where(aircons.c.id == aircon_id)
                    .with_for_update(key_share=True, read=True)
                ).first()
                if locked_aircon is None:
                    raise AppException(DeviceErrorCode.NODE_NOT_IN_STORE)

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
                #     한 문장이라 선점자가 여럿이어도 전부 푼다(부분 유니크 밖의 OFFLINE
                #     행까지). `nodes.status='OFFLINE'` 을 쓰는 코드가 0건이라 그 여럿이
                #     되는 도달 경로는 없다.
                session.execute(
                    update(nodes)
                    .where(
                        nodes.c.aircon_id == aircon_id,
                        nodes.c.node_type == locked["node_type"],
                        nodes.c.id != node_id,
                    )
                    .values(aircon_id=None, updated_at=func.now())
                )

                # (3) 신규 점유. 먼저 **대상 노드 행 자체를 잠근다** — (1)의 락은
                #     `of=hubs` 라 노드 행을 안 잡아서, 여기까지 오는 동안 그 노드의
                #     `aircon_id` 가 다른 세션의 페어링으로 바뀔 수 있다. 경계 술어는
                #     쓰는 UPDATE 와 **같은 것**을 여기에도 건다(둘 중 하나만 고치는 변경을
                #     막기 위해 표현식을 공유한다).
                claimed = (
                    session.execute(
                        select(nodes)
                        .where(nodes.c.id == node_id, self._hub_is_in_the_aircons_store(aircon_id))
                        .with_for_update(of=nodes)
                    )
                    .mappings()
                    .one_or_none()
                )
                if claimed is None:
                    raise AppException(DeviceErrorCode.NODE_NOT_IN_STORE)

                # (3-1) 잠근 행 → 엔티티 복원(저장값 그대로) → **판정은 엔티티가 진다.**
                #     `pair_with` 가 `NODE_ALREADY_PAIRED` 를 내면 아래 UPDATE 는 발행되지
                #     않고, (2)의 축출까지 함께 롤백된다(`write_tx` 가 커밋 없이 끝난다).
                entity = self._node(claimed)
                entity.pair_with(aircon_id, now=now)

                # (3-2) 되쓰기. 엔티티가 바꾼 두 필드만 적는다 — `updated_at` 만 엔티티 값이
                #     아니라 DB 시계다(리포트 경로와 같은 시계여야 한다, 포트 docstring).
                #     경계 술어가 **이 UPDATE 의 WHERE 안**에 있다.
                row = (
                    session.execute(
                        update(nodes)
                        .where(nodes.c.id == node_id, self._hub_is_in_the_aircons_store(aircon_id))
                        .values(aircon_id=entity.aircon_id, updated_at=func.now())
                        .returning(*nodes.c)
                    )
                    .mappings()
                    .first()
                )
                # (3-3) 지금 배치에서는 도달 불가다 — (3)이 같은 술어로 행을 잡은 뒤라 이 문장 밑에서
                #     0행이 될 수 없다. 그래도 막는 이유는 (1)·(3)·(3-2) 중 한쪽 술어만
                #     손대는 것이 실제로 일어나는 변경이기 때문이다. 그 순간 여기가 0행이
                #     되고, 방어가 없으면 `to_node(None)` 이 TypeError 로 터져 타입 있는
                #     4xx 가 무번역 500 으로 열화한다.
                if row is None:
                    raise AppException(DeviceErrorCode.NODE_NOT_IN_STORE)
        except IntegrityError as exc:
            # `uq_nodes_active_aircon_type`(에어컨당 살아있는 노드는 타입별 1개) 위반을
            # 도메인 실패로 번역한다. 안 잡으면 무번역 500 이 나간다 — 경쟁을 막는 것은
            # DB 이고 여기가 지는 것은 번역뿐이다.
            #
            # 축출(2)과 점유(3)가 한 트랜잭션이라 이 번역이 도달하는 경로는 **다른 세션의
            # 페어링과 겹칠 때**뿐이다. 창이 좁다는 것이 번역을 걷을 근거는 아니다.
            if "uq_nodes_active_aircon_type" in str(exc.orig):
                raise AppException(DeviceErrorCode.AIRCON_NODE_SLOT_TAKEN) from exc
            raise
        # 갱신된 행으로 재구성해 반환. 저장값 그대로다 — 쓰기 응답에 표시 판정을 담으면
        # "방금 저장한 것"과 "화면에 보이는 것"이 갈린다.
        return self._node(row)

    def unpair_all(self, *, hub_id: UUID) -> int:
        """그 허브 밑 노드의 에어컨 연결을 한 문장으로 끊는다. 푼 수를 돌려준다.

        `Node.unpair` 를 행마다 안 태우는 근거는 포트 docstring 에 있다 — 그 메서드에
        판정이 없어서(멱등, 순수 대입) 한 문장으로 해도 잃는 것이 없다.

        NOTE `aircon_id IS NOT NULL` 술어가 **필수**다 — rowcount 가 그대로 HTTP 본문의
        `unpaired_nodes` 라, 없으면 이미 풀려 있던 노드까지 세어 응답 숫자가 조용히
        틀려진다(허브에 노드 3개·물린 것 2개인 배치가 그 차이를 낸다).

        NOTE 매장 경계도 락도 여기 없다 — 부르는 쪽(`HubService.unassign`)이 같은
        `UnitOfWork` 안에서 허브 행을 경계 술어와 함께 `FOR UPDATE` 로 이미 잡은
        뒤다(잠그는 순서 hubs → nodes). 이 슬롯을 그 순서 밖에서 부르지 마라 —
        `claim_slot` 이 hubs 를 먼저 잡으므로 뒤집으면 데드락이다.
        """
        nodes = NodeRow.__table__
        with write_tx(self.session_factory) as session:
            return session.execute(
                update(nodes)
                .where(nodes.c.hub_id == hub_id, nodes.c.aircon_id.isnot(None))
                .values(aircon_id=None, updated_at=func.now())
            ).rowcount

    # ------------------------------------------------------------------ #
    # R                                                                    #
    # ------------------------------------------------------------------ #

    def find(self, node_id: UUID, *, for_update: bool = False) -> Optional[Node]:
        nodes = NodeRow.__table__
        statement = select(nodes).where(nodes.c.id == node_id)
        if for_update:
            # 고칠 셈으로 읽는 자리 — 계약은 포트 docstring 이 진다. 이 슬롯은 주변
            # `UnitOfWork` 세션에 합류하지 않으므로 락은 아래 `with` 가 끝나며 풀린다.
            statement = statement.with_for_update()
        with self.session_factory() as session:
            # `.first()` 가 아니라 `.one_or_none()` — 이 슬롯은 "단건"을 반환형(`| None`)으로
            # 주장하고, 그 주장을 지지하는 것은 PK 유일성뿐이다.
            row = session.execute(statement).mappings().one_or_none()
        if row is None:
            return None
        # 저장값 그대로 — 이 결과가 페어링·작업서 검증의 판정 입력이다.
        return self._node(row)

    def find_many(self, node_ids: Sequence[UUID]) -> list[Node]:
        """id 묶음 한 문장. 포트 docstring 참조."""
        if not node_ids:
            return []
        nodes = NodeRow.__table__
        statement = select(nodes).where(nodes.c.id.in_(list(node_ids)))
        with self.session_factory() as session:
            rows = session.execute(statement).mappings().all()
        return [self._node(row) for row in rows]

    def find_by(self, *, mac_address: str, for_update: bool = False) -> Optional[Node]:
        nodes = NodeRow.__table__
        statement = select(nodes).where(nodes.c.mac_address == mac_address)
        if for_update:
            # `find` 와 같다. 없는 MAC 을 잠가도 `announce` 의 신규 삽입은 안 막힌다
            # (0행 락 — 포트 docstring 의 실측). 그 경쟁은 `uq_nodes_mac_address` 몫이다.
            statement = statement.with_for_update()
        with self.session_factory() as session:
            # `.one_or_none()` — `uq_nodes_mac_address`(조건 없는 전면 유니크, NOT NULL
            # 컬럼)가 단건을 보장한다. 그 보장이 무너지는 날 `.first()` 는 두 행 중
            # 아무거나 조용히 돌려주고, 반환형의 `| None` 이 거짓말이 된다.
            row = session.execute(statement).mappings().one_or_none()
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
            #     `uq_nodes_active_aircon_type` 에서 빠져 한 슬롯에 노드 둘이 저장된다.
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
            #     NOTE `updated_at` 만 엔티티 값이 아니라 **DB 시계**(`func.now()`)다.
            #     같은 컬럼을 리포트 경로(`announce`)가 `now()` 로 찍고 있고
            #     `nodes.updated_at` 은 DTO 없이 그대로 나가는 wire 값이라, 여기서 앱
            #     시계를 쓰면 **한 컬럼이 두 시계로 갈린다**.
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
            # (4-1) 지금 배치에서는 도달 불가다 — (1)의 락 술어와 (4)의 UPDATE 술어가 같은 `id` 라
            #     락이 잡힌 행은 반드시 갱신된다. 그래도 막는 이유는 두 술어 중 한쪽만
            #     손대는 것(예: 경계 arm 추가)이 실제로 일어나는 변경이기 때문이다.
            #     그 순간 여기가 0행이 되고, 방어가 없으면 (5)의 `to_node(None)` 이
            #     TypeError 로 터져 타입 있는 404 가 무번역 500 으로 열화한다.
            if row is None:
                raise AppException(DeviceErrorCode.NODE_NOT_FOUND)
        # (5) 갱신된 행으로 재구성해 반환. 저장값 그대로다.
        return self._node(row)
