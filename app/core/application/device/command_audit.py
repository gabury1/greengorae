"""application · Helper — 허브·노드로 나가는 명령의 감사 발행. 여섯 유즈케이스가 공유하는 한 자리."""

import logging

from app.core.domain.models.auth.values.session import DashboardSession

logger = logging.getLogger(__name__)


def emit_command_audit(
    *,
    event: str,
    message: str,
    admin: DashboardSession,
    hub_id: str,
    cmd_id: int,
    node_mac: str | None = None,
) -> None:
    """명령 한 건을 감사 한 줄로 남긴다.

    NOTE 이 줄이 뜻하는 것은 **"명령을 접수했다"**이지 "장비가 그렇게 됐다"가 아니다.
    발행은 제어 워커가 하고 결과는 ACK 로 따로 온다(`CommandAckService.process_ack`). `cmd_id` 가
    둘을 잇는 열쇠라 감사에도 반드시 싣는다.

    Args:
        event: 감사 이벤트 식별자. 명령 종류마다 다르고 유즈케이스가 소유한다.
        message: 사람이 읽을 한 줄.
        admin: 명령을 시킨 관리자. `member_id` 가 이 감사의 존재 이유다.
        hub_id: 명령이 나갈 허브의 MAC.
        cmd_id: 명령 번호. 기록할 때 정해져 있다.
        node_mac: 노드를 겨냥한 명령이면 그 노드. 허브 전역 명령이면 생략한다.
    """
    payload: dict = {"member_id": admin.member_id, "hub_id": hub_id, "cmd_id": cmd_id}
    if node_mac is not None:
        payload["node_mac"] = node_mac
    logger.info(
        message,
        extra={"_obs": {"event": event, "log_group": "audit", "payload": payload}},
    )
