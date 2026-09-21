"""application · Helper — 노드-에어컨 매핑 변경과 허브 배치·되돌리기의 감사 발행."""

import logging
from uuid import UUID

from app.core.domain.models.auth.values.session import DashboardSession

logger = logging.getLogger(__name__)


def emit_node_pairing_audit(
    *,
    event: str,
    message: str,
    admin: DashboardSession,
    aircon_id: UUID,
    node_id: UUID,
) -> None:
    """매핑 변경 하나를 감사 한 줄로 남긴다.

    Args:
        event: `node_paired` · `node_unpaired`.
        message: 사람이 읽을 한 줄.
        admin: 그 일을 시킨 관리자. `member_id` 가 이 감사의 존재 이유다.
        aircon_id, node_id: 어느 매핑이 움직였나. **한 줄에 하나씩** 남긴다 — 배치 요청을
            한 줄로 뭉치면 무엇이 붙었는지가 사라진다.
    """
    logger.info(
        message,
        extra={
            "_obs": {
                "event": event,
                "log_group": "audit",
                "payload": {
                    "member_id": admin.member_id,
                    "aircon_id": str(aircon_id),
                    "node_id": str(node_id),
                },
            }
        },
    )


def emit_node_placement_audit(
    *,
    event: str,
    message: str,
    actor_member_id: str,
    hub_id: UUID,
    node_id: UUID,
    **detail: object,
) -> None:
    """허브 밑 노드 배치·되돌리기 하나를 감사 한 줄로 남긴다.

    `emit_node_pairing_audit`(노드-에어컨 매핑)과 다른 축이다 — 이쪽은 "누가 어느 노드를
    어느 허브에 붙이고 뗐나"를 남긴다.

    Args:
        event: `node_placed_on_hub` · `node_unplaced_from_hub`.
        message: 사람이 읽을 한 줄.
        actor_member_id: 그 일을 시킨 사람. 이 감사의 존재 이유다.
        hub_id, node_id: 어느 배치가 움직였나.
        detail: 사건마다 다른 것 — `mac_address`(공통), `store_id`·`hub_mac`·`revision`·
            `published`(그 발행 결과), 배치가 이동이었으면 `moved_from_hub_id` 등
            옛 허브 쪽 같은 필드, 되돌리기면 `unpaired_aircon_id`.
    """
    logger.info(
        message,
        extra={
            "_obs": {
                "event": event,
                "log_group": "audit",
                "payload": {
                    "member_id": actor_member_id,
                    "hub_id": str(hub_id),
                    "node_id": str(node_id),
                    **detail,
                },
            }
        },
    )
