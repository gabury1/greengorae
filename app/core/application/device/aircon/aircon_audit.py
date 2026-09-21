"""application · Helper — 에어컨 쓰기 셋(등록·수정·삭제)의 감사 발행."""

import logging
from uuid import UUID

from app.core.domain.models.auth.values.session import DashboardSession

logger = logging.getLogger(__name__)


def emit_aircon_audit(
    *,
    event: str,
    message: str,
    admin: DashboardSession,
    store_id: UUID,
    aircon_id: UUID,
    **detail: object,
) -> None:
    """에어컨 사건 하나를 감사 한 줄로 남긴다.

    Args:
        event: 감사 이벤트 식별자(`aircon_created` 등). 유즈케이스가 소유한다.
        message: 사람이 읽을 한 줄.
        admin: 그 일을 시킨 관리자. `member_id` 가 이 감사의 존재 이유다.
        store_id, aircon_id: 대상. 셋이 공유하는 공통 키라 여기서 모양을 고정한다.
        detail: 사건마다 다른 것 — 등록이면 `brand`·`protocol`, 수정이면 `changed`,
            삭제면 `unpaired_nodes`.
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
                    "aircon_id": str(aircon_id),
                    **detail,
                },
            }
        },
    )
