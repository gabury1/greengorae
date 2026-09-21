"""application · Helper — 허브 등록·해제·화이트리스트 동기화의 감사 발행."""

import logging
from uuid import UUID

logger = logging.getLogger(__name__)


def emit_hub_audit(
    *,
    event: str,
    message: str,
    actor_member_id: str,
    store_id: UUID,
    hub_id: UUID,
    hub_mac: str,
    **detail: object,
) -> None:
    """허브 사건 하나를 감사 한 줄로 남긴다.

    Args:
        event: 감사 이벤트 식별자(`hub_registered`·`hub_unregistered`·
            `hub_whitelist_sync_requested`).
        message: 사람이 읽을 한 줄.
        actor_member_id: 그 일을 시킨 사람. 이 감사의 존재 이유다.
        store_id, hub_id, hub_mac: 대상. `hub_mac` 을 함께 싣는 것은 MQTT 로그가 MAC 으로
            말하기 때문이다 — 그 둘을 맞춰 보려면 같은 줄에 있어야 한다.
        detail: 사건마다 다른 것 — 해제면 `unpaired_nodes`, 화이트리스트 동기화면
            `revision`·`published`.
    """
    logger.info(
        message,
        extra={
            "_obs": {
                "event": event,
                "log_group": "audit",
                "payload": {
                    "member_id": actor_member_id,
                    "store_id": str(store_id),
                    "hub_id": str(hub_id),
                    "hub_mac": hub_mac,
                    **detail,
                },
            }
        },
    )
