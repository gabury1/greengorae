"""application · Helper — 기기 대장 쓰기(등록·수정·삭제·폐기)의 감사 발행."""

import logging

from app.core.domain.models.auth.values.session import DashboardSession

logger = logging.getLogger(__name__)


def emit_device_audit(
    *,
    event: str,
    message: str,
    admin: DashboardSession,
    mac_address: str,
    device_type: str,
    **detail: object,
) -> None:
    """대장 사건 하나를 감사 한 줄로 남긴다.

    **쓰기 뒤에 부른다.** 실패하면 예외로 여기 못 오므로 "등록됐다" 가 거짓이 되지 않는다
    (`hub_audit` 규약과 같다).

    Args:
        event: 감사 이벤트 식별자(`device_registered` 등). 유즈케이스가 소유한다.
        message: 사람이 읽을 한 줄.
        admin: 그 일을 시킨 관리자. `member_id` 가 이 감사의 존재 이유다.
        mac_address: 대상 물건의 자연키. 대장에는 서버가 채번한 id 가 없어 **이것이 유일한
            식별자**이고, MQTT 로그·기기 토픽이 말하는 것도 같은 값이라 그 둘을 맞춰 보려면
            같은 줄에 있어야 한다.
        device_type: 그 물건의 종류. 대장 사건은 종류별로 파장이 달라(허브는 매장 관문,
            노드는 슬롯) 사후에 그것으로 갈라 읽는다.
        detail: 사건마다 다른 것 — 수정이면 `changed`, 용도 전환이면 `unpaired_from`.
    """
    logger.info(
        message,
        extra={
            "_obs": {
                "event": event,
                "log_group": "audit",
                "payload": {
                    "member_id": admin.member_id,
                    "mac_address": mac_address,
                    "device_type": device_type,
                    **detail,
                },
            }
        },
    )
