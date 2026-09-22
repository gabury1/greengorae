"""application · Helper — 존 쓰기 여덟 중 여섯(생성·수정·삭제·배정·해제·시간표 저장)의 감사 발행."""

import logging
from uuid import UUID

logger = logging.getLogger(__name__)


def emit_zone_audit(
    *,
    event: str,
    message: str,
    actor_member_id: UUID,
    store_id: UUID,
    zone_id: UUID,
    **detail: object,
) -> None:
    """존 사건 하나를 감사 한 줄로 남긴다.

    Args:
        event: 감사 이벤트 식별자(`zone_created`·`zone_updated`·`zone_deleted`·
            `zone_aircon_assigned`·`zone_aircon_detached`·`zone_schedule_saved`).
            유즈케이스가 소유한다. **붙이기와 떼기가 다른 이름인 것이 계약이다** — 한
            이름이면 로그에서 `event` 로 걸러 해제가 배정으로 집계된다.
        message: 사람이 읽을 한 줄.
        actor_member_id: 그 일을 시킨 회원. 이 감사의 존재 이유다 — 페이로드에는
            `member_id` 로 싣는다.
        store_id, zone_id: 대상. 여섯이 공유하는 공통 키라 여기서 모양을 고정한다.
        detail: 사건마다 다른 것 — 생성이면 `name`, 수정이면 `changed`, 배정·해제면
            `aircon_id`, 시간표 저장이면 `entry_count`·`op_count`·`cause`·`saved_at`. 배정을 한 대씩
            다루므로 목록이 아니라 단건이다.
    """
    logger.info(
        message,
        extra={
            "_obs": {
                "event": event,
                "log_group": "audit",
                "payload": {
                    "member_id": str(actor_member_id),
                    "store_id": str(store_id),
                    "zone_id": str(zone_id),
                    **detail,
                },
            }
        },
    )
