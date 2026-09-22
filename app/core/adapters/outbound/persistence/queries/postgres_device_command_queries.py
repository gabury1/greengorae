"""adapters/outbound · PostgresRepository — `DeviceCommandQueries` 의 Postgres 구현."""

from __future__ import annotations

from typing import Optional

from sqlalchemy import Text, and_, case, cast, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.adapters.outbound.persistence.orm.device import AirconRow, HubRow, NodeRow
from app.core.ports.contracts.control import ManualControlTargetView
from app.core.ports.queries.device_command_queries import DeviceCommandQueries


class PostgresDeviceCommandQueries(DeviceCommandQueries):
    """정본 저장소(`PostgresDeviceCommandRepository`)와 같은 `sessionmaker` 를 받는다.

    `command_ack_ttl_seconds` 는 받지 않는다 — 명령 INSERT 의 `expires_at` 계산에만 쓰이는
    값이라 조회 쪽에서는 죽은 인자가 된다.
    """

    def __init__(self, session_factory: sessionmaker[Session]):
        self.session_factory = session_factory

    def get_manual_control_target(
        self,
        store_id: str,
        aircon_id: str,
    ) -> Optional[ManualControlTargetView]:
        """계약은 포트에 있다. 여기서는 그 모양을 SQL 로 어떻게 세우는지만 적는다.

        NOTE **거르는 것은 매장 경계뿐이다.** 상태(에어컨 ACTIVE·노드/허브 ONLINE)는
        `WHERE` 에서 빼고 값으로 실어 나른다 — 쏠 수 있는지는 응용층이 판정한다.
        """
        aircons = AirconRow.__table__
        nodes = NodeRow.__table__
        hubs = HubRow.__table__
        statement = (
            select(
                cast(aircons.c.id, Text).label("aircon_id"),
                aircons.c.status.label("aircon_status"),
                cast(nodes.c.id, Text).label("ir_node_id"),
                nodes.c.status.label("ir_node_status"),
                nodes.c.mac_address.label("ir_node_mac"),
                cast(hubs.c.id, Text).label("hub_id"),
                hubs.c.status.label("hub_status"),
                hubs.c.mac_address.label("hub_mac"),
            )
            # 노드·허브는 왼쪽조인 — 없으면 그 필드가 `None` 으로 오고, 그것 자체가
            # "아직 안 붙었다"는 답이다. 안쪽조인이면 그 사실이 행 부재로 사라진다.
            .select_from(
                aircons.outerjoin(
                    nodes,
                    and_(nodes.c.aircon_id == aircons.c.id, nodes.c.node_type == "IR_NODE"),
                ).outerjoin(hubs, hubs.c.id == nodes.c.hub_id)
            )
            # 거르는 것은 매장 경계뿐이다 — 남의 매장 에어컨은 애초에 답하지 않는다.
            .where(
                aircons.c.id == aircon_id,
                aircons.c.store_id == store_id,
            )
            # IR 노드가 여럿이면 하나를 골라야 한다 — ONLINE 인 것 우선, 그 다음 오래된 것.
            # 교체하며 옛 노드가 PROVISIONING 으로 남는 경우가 있어 순서를 못박는다.
            .order_by(
                case((nodes.c.status == "ONLINE", 0), else_=1),
                case((hubs.c.status == "ONLINE", 0), else_=1),
                nodes.c.created_at.asc(),
            )
            .limit(1)
        )

        with self.session_factory() as session:
            row = session.execute(statement).mappings().first()

        if row is None:
            return None
        return ManualControlTargetView(
            aircon_id=row["aircon_id"],
            aircon_status=row["aircon_status"],
            ir_node_id=row["ir_node_id"],
            ir_node_status=row["ir_node_status"],
            ir_node_mac=row["ir_node_mac"],
            hub_id=row["hub_id"],
            hub_status=row["hub_status"],
            hub_mac=row["hub_mac"],
        )
