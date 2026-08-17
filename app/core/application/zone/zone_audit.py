"""application · Helper — 존 쓰기 다섯(생성·수정·삭제·배정·해제)의 감사 발행.

목적: "누가 어느 존에 무슨 일을 했나" 를 한 모양으로 남긴다.
경계: 판정하지 않는다. 무엇을 했는지는 유즈케이스가 이미 정했고 여기는 옮기기만 한다.
왜 한 자리인가: 다섯이 각자 payload 를 조립하면 한 곳만 키를 늘리는 날이 온다. 그때 감사는
      "어떤 사건은 행위자가 있고 어떤 건 없는" 상태가 되어 한 축으로 못 읽는다.
      `aircon_audit.py` 가 이 양식의 본이고, 그 갈래는 등록만 인라인 조립으로 남아
      (`CreateAirconUsecase`) 레포가 부채로 지적한 자리다 — 존은 **처음부터** 헬퍼를 쓴다.
"""

import logging
from uuid import UUID

from app.core.domain.models.auth.values.session import DashboardSession

logger = logging.getLogger(__name__)


def emit_zone_audit(
    *,
    event: str,
    message: str,
    admin: DashboardSession,
    store_id: UUID,
    zone_id: UUID,
    **detail: object,
) -> None:
    """존 사건 하나를 감사 한 줄로 남긴다.

    Args:
        event: 감사 이벤트 식별자(`zone_created`·`zone_updated`·`zone_deleted`·
            `zone_aircon_assigned`·`zone_aircon_detached`). 유즈케이스가 소유한다. **붙이기와
            떼기가 다른 이름인 것이 계약이다** — 한 이름이면 로그에서 `event` 로 걸러 해제가
            배정으로 집계된다.
        message: 사람이 읽을 한 줄.
        admin: 그 일을 시킨 관리자. `member_id` 가 이 감사의 존재 이유다.
        store_id, zone_id: 대상. 넷이 공유하는 공통 키라 여기서 모양을 고정한다.
        detail: 사건마다 다른 것 — 생성이면 `name`, 수정이면 `changed`, 배정·해제면
            `aircon_id`. 배정을 한 대씩 다루므로 목록이 아니라 단건이다.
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
                    "zone_id": str(zone_id),
                    **detail,
                },
            }
        },
    )
