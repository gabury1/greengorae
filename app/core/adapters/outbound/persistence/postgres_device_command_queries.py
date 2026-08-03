"""adapters/outbound · PostgresRepository — `DeviceCommandQueries` 의 Postgres 구현.

수동 제어의 "쏠 수 있는 대상"(에어컨 + IR 노드 + 허브 조인) 투영만 진다. 쓰기는 없다 —
`device_commands` 레코드 생성·ACK/실패 마킹은 `postgres_device_command_repository.py` 소관이고
그쪽과는 파일 단위로 남남이다(import-linter 독립성 계약).

- 질의는 SQLAlchemy Core `select()` 표현식(ORM 엔티티 `__table__`)으로 짠다.
- 읽기뿐이라 `write_tx()` 를 쓰지 않는다 — `session_factory()` 를 직접 열어 커밋 없이
  `with` 종료 시 `Session.close()` 의 암묵 rollback 으로 닫는다.

NOTICE 이 질의는 한동안 `device_command_projections.py` 라는 공유 모듈에 있었다. 정본 저장소의
`issue_manual_control` 이 INSERT 직전에 대상을 재조회했고, 두 어댑터가 서로를 import 할 수
없어 조회 본문을 밖으로 뺐던 것이다. 그 메서드는 2026-08-02 에 `create` 로 접히며 재조회를
걷었고(잘못된 쓰기를 실제로 막는 것은 FK 제약이라, 다른 세션에서 하던 재조회는 TOCTOU 를
닫지도 못했다) **공유할 상대가 사라졌다.** 2026-08-03 에 여기로 되돌린다 — 소비자가 하나뿐인
조회를 공유 모듈에 두면 그 파일의 존재 이유가 거짓말이 된다.
"""

from __future__ import annotations

from typing import Optional

from sqlalchemy import Text, case, cast, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.adapters.outbound.persistence.orm.device import AirconRow, HubRow, NodeRow
from app.core.ports.contracts.dashboard import ManualControlTargetView
from app.core.ports.queries.device_command_queries import DeviceCommandQueries


class PostgresDeviceCommandQueries(DeviceCommandQueries):
    """정본 저장소(`PostgresDeviceCommandRepository`)와 같은 `sessionmaker` 를 받는다.

    `command_ack_ttl_seconds` 는 받지 않는다 — 명령 INSERT 의 `expires_at` 계산에만 쓰이는
    값이라 조회 쪽에서는 죽은 인자가 된다.
    """

    def __init__(self, session_factory: sessionmaker[Session]):
        self.session_factory = session_factory

    def get_dashboard_manual_control_target(
        self,
        store_id: str,
        aircon_id: str,
    ) -> Optional[ManualControlTargetView]:
        """계약은 포트에 있다. 여기서는 여섯 조건을 SQL 로 어떻게 거는지만 적는다.

        NOTICE **여섯 조건이 하나의 `None` 으로 뭉개진다** — 없는 에어컨·남의 매장·철거된
        에어컨·IR 노드 미배정·노드 오프라인·허브 오프라인이 구별되지 않는다. 부르는 쪽은
        그것을 `DASHBOARD_AIRCON_NOT_FOUND`(404) 하나로 답하므로 운영자는 "에어컨을 찾을 수
        없다"만 본다. 실측(2026-08-03): 본죽&비빔밥 안양성원점 두 대가 **IR 노드 미배정**으로
        여기 걸리는데, 목록 조회는 `ACTIVE` 만 봐서 화면에는 그 에어컨이 보인다.
        """
        aircons = AirconRow.__table__
        nodes = NodeRow.__table__
        hubs = HubRow.__table__
        statement = (
            select(
                cast(aircons.c.id, Text).label("aircon_id"),
                cast(hubs.c.id, Text).label("hub_id"),
                cast(nodes.c.id, Text).label("ir_node_id"),
                hubs.c.mac_address.label("hub_mac"),
                nodes.c.mac_address.label("ir_node_mac"),
            )
            .select_from(
                aircons.join(nodes, nodes.c.aircon_id == aircons.c.id).join(hubs, hubs.c.id == nodes.c.hub_id)
            )
            .where(
                aircons.c.id == aircon_id,
                aircons.c.store_id == store_id,
                aircons.c.status == "ACTIVE",
                nodes.c.node_type == "IR_NODE",
                nodes.c.status.in_(("ONLINE", "PROVISIONING")),
                hubs.c.status.in_(("ONLINE", "PROVISIONING")),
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
            hub_id=row["hub_id"],
            ir_node_id=row["ir_node_id"],
            hub_mac=row["hub_mac"],
            ir_node_mac=row["ir_node_mac"],
        )
