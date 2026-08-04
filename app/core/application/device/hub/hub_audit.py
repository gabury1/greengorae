"""application · Helper — 허브 등록·해제의 감사 발행.

목적: "누가 어느 허브를 매장에 붙이고 뗐나" 를 한 모양으로 남긴다.
경계: 판정하지 않는다. 무엇을 했는지는 유즈케이스가 이미 정했고 여기는 옮기기만 한다.

왜 응용 층인가: 감사의 존재 이유가 **행위자**인데 도메인 서비스는 세션을 몰라야 한다.
      2026-08-05 까지 이 감사가 `hub_service` 에 있었고, 그래서 payload 에 `member_id` 가
      구조적으로 실릴 수 없었다 — 자리를 옮겨야 풀리는 문제였다.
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
