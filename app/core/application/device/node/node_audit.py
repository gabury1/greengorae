"""application · Helper — 노드-에어컨 매핑 변경의 감사 발행.

목적: "누가 어느 노드를 어느 에어컨에 붙이고 뗐나" 를 한 모양으로 남긴다.
경계: 판정하지 않는다. 무엇을 했는지는 유즈케이스가 이미 정했고 여기는 옮기기만 한다.

왜 응용 층인가: 감사의 존재 이유가 **행위자**인데 도메인 서비스는 세션을 몰라야 한다.
      2026-08-05 까지 `node_paired` 가 `node_service` 에 있었고, 그래서 payload 에
      `member_id` 가 구조적으로 실릴 수 없었다(허브·에어컨과 같은 자리였다).
"""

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
