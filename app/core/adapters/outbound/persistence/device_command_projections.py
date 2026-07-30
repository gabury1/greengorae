"""device_command 어댑터 두 갈래가 함께 쓰는 수동 제어 대상 조회.

정본 저장소(`postgres_device_command_repository.py`)와 조회 구현
(`postgres_device_command_queries.py`)이 파일 단위로 갈라지면서 서로를 import 할 수 없게
됐다 — import-linter 독립성 계약이 파일 단위라, 한쪽이 다른 쪽의 private 헬퍼를 부르면 그
계약이 무의미해진다. 그런데 수동 제어 대상 투영(`ManualControlTargetView`)은 양쪽이 다
필요하다: 조회 쪽은 usecase의 대상 조회 자체로, 정본 쪽은
`create_dashboard_manual_control_records`가 INSERT 할 node_id·hub_id를 얻고 usecase 확인과
이 트랜잭션 사이의 TOCTOU(대상이 방금 오프라인/삭제)를 잡는 데 쓴다. 그래서 그 조회
한 덩이만 여기로 끌어올린다 — `row_converters.py`·`membership_helpers.py`·
`device_row_converters.py`·`work_order_projections.py`와 같은 선례다. `postgres_` 접두사가
없는 파일이라 래칫·독립성 계약 어디에도 걸리지 않는다.

`_fetch_manual_control_target`은 원래 저장소 메서드였지만 인스턴스 상태로는
`session_factory` 하나만 쓰고 있었으므로, `session`을 인자로 받는 모듈 함수로 옮겼다 —
세션을 여는 쪽이 호출자로 올라갈 뿐 "메서드 하나 = Session 하나" 경계는 그대로다.
질의 본문은 한 글자도 바뀌지 않았다(사본 금지 — 양쪽에서 조인·정렬 조건이 갈리는 것을
막기 위함).
"""

from typing import Optional

from sqlalchemy import Text, case, cast, select
from sqlalchemy.orm import Session

from app.core.adapters.outbound.persistence.orm.device import AirconRow, HubRow, NodeRow
from app.core.ports.contracts.dashboard import ManualControlTargetView


def _fetch_manual_control_target(
    session: Session,
    store_id: str,
    aircon_id: str,
) -> Optional[ManualControlTargetView]:
    aircons = AirconRow.__table__
    nodes = NodeRow.__table__
    hubs = HubRow.__table__
    row = (
        session.execute(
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
            .order_by(
                case((nodes.c.status == "ONLINE", 0), else_=1),
                case((hubs.c.status == "ONLINE", 0), else_=1),
                nodes.c.created_at.asc(),
            )
            .limit(1)
        )
        .mappings()
        .first()
    )

    if row is None:
        return None

    return ManualControlTargetView(
        aircon_id=row["aircon_id"],
        hub_id=row["hub_id"],
        ir_node_id=row["ir_node_id"],
        hub_mac=row["hub_mac"],
        ir_node_mac=row["ir_node_mac"],
    )
