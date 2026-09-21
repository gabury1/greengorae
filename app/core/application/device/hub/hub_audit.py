"""application · Helper — 허브 등록·해제의 감사 발행.

목적: "누가 어느 허브를 매장에 붙이고 뗐나" 를 한 모양으로 남긴다.
경계: 판정하지 않는다. 무엇을 했는지는 유즈케이스가 이미 정했고 여기는 옮기기만 한다.

왜 응용 층인가: 감사의 존재 이유가 **행위자**인데 도메인 서비스는 세션을 몰라야 한다.
"""

import logging
from uuid import UUID

from app.core.domain.models.auth.values.session import DashboardSession

logger = logging.getLogger(__name__)


def emit_hub_audit(
    *,
    event: str,
    message: str,
    admin: DashboardSession,
    store_id: UUID,
    hub_id: UUID,
    hub_mac: str,
    **detail: object,
) -> None:
    """허브 사건 하나를 감사 한 줄로 남긴다.

    Args:
        event: 감사 이벤트 식별자(`hub_registered`·`hub_unregistered`).
        message: 사람이 읽을 한 줄.
        admin: 그 일을 시킨 관리자. `member_id` 가 이 감사의 존재 이유다.
        store_id, hub_id, hub_mac: 대상. `hub_mac` 을 함께 싣는 것은 MQTT 로그가 MAC 으로
            말하기 때문이다 — 그 둘을 맞춰 보려면 같은 줄에 있어야 한다.
        detail: 사건마다 다른 것 — 해제면 `unpaired_nodes`.
    """
    logger.info(
        message,
        extra={
            "_obs": {
                "event": event,
                "log_group": "audit",
                "payload": {
                    "member_id": admin.member_id,
                    "store_id": str(store_id),
                    "hub_id": str(hub_id),
                    "hub_mac": hub_mac,
                    **detail,
                },
            }
        },
    )


def emit_hub_whitelist_sync_audit(
    *,
    admin: DashboardSession,
    store_id: UUID,
    hub_id: UUID,
    hub_mac: str,
    revision: int,
    published: bool,
) -> None:
    """수동 동기화(허브 화이트리스트 설계 §7 `SyncHubWhitelistUsecase`) 한 번을 남긴다.

    배치·해제(`emit_node_placement_audit`)와 달리 노드 대상이 없다 — 이 사건의 주어는
    허브 하나이고, 무엇을 시켰는지는 "지금 계산한 목록을 다시 보내라"뿐이다.

    Args:
        admin: 동기화를 누른 관리자. `member_id` 가 이 감사의 존재 이유다.
        store_id, hub_id, hub_mac: 대상.
        revision, published: 그 발행의 결과(`HubWhitelistPublishResult`) — 발행이
            실패해도(브로커 다운) 감사는 "눌렀다"는 사실 자체를 남긴다.
    """
    logger.info(
        "허브 화이트리스트 수동 동기화",
        extra={
            "_obs": {
                "event": "hub_whitelist_sync_requested",
                "log_group": "audit",
                "payload": {
                    "member_id": admin.member_id,
                    "store_id": str(store_id),
                    "hub_id": str(hub_id),
                    "hub_mac": hub_mac,
                    "revision": revision,
                    "published": published,
                },
            }
        },
    )
