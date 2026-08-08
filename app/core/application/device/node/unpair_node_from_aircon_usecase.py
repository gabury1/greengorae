"""application · Usecase — 노드 하나를 에어컨에서 뗀다.

노드 하나를 에어컨에서 떼고, 누가 뗐는지 감사로 남긴다. 판정은 짓지 않는다 — 소속
불일치를 어떻게 다룰지는 도메인이 진다.

- 밟는 순서: `NodeService.unpair` 로 잠금·소속 판정·해제 → 해제 뒤 `node_audit` 로 감사 발행.
- 규칙을 맡기는 도메인 서비스: `NodeService.unpair`(잠금·판정·해제를 한 트랜잭션으로).
- 트랜잭션 경계: `NodeService.unpair` 안이다 — 이 유즈케이스는 따로 열지 않는다.
"""

from datetime import datetime
from typing import Callable
from uuid import UUID

from app.common.clock import utc_now
from app.core.application.device.node.node_audit import emit_node_pairing_audit
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.domain.services.device.node_service import NodeService


class UnpairNodeFromAirconUsecase:
    """노드 하나를 에어컨에서 떼고, 누가 뗐는지 남긴다.

    소속 판정(`Node.is_paired_with`)과 해제가 저장소 U 슬롯의 한 트랜잭션 안에 있다.
    판정과 해제를 분리하면 그 사이 노드가 다른 에어컨으로 옮겨갈 때 엉뚱한 페어링이
    풀리는 창이 생긴다.
    """

    def __init__(
        self,
        node_service: NodeService,
        clock: Callable[[], datetime] = utc_now,
    ):
        self.node_service = node_service
        self.clock = clock

    def execute(self, *, admin: DashboardSession, node_id: UUID, aircon_id: UUID) -> None:
        """노드를 에어컨에서 뗀다.

        1. 잠금·소속 판정·해제를 `NodeService.unpair` 한 트랜잭션에 맡긴다.
        2. 누가 뗐는지 감사로 남긴다 — 해제 뒤여야 "풀렸다" 가 거짓이 되지 않는다.

        규칙(소속 불일치를 NODE_NOT_FOUND 로 은폐하는 판단)은 도메인이 진다 —
        유스케이스는 절차 순서만 소유한다.

        Args:
            admin: 떼는 관리자. `member_id` 가 감사에 실린다.
            node_id: 뗄 노드.
            aircon_id: 그 노드가 물려 있어야 하는 에어컨. 불일치면 거절된다.

        Raises:
            AppException(DeviceErrorCode.NODE_NOT_FOUND): 노드가 없거나 그 에어컨에
                물려 있지 않을 때. 둘을 같은 코드로 낸다 — 없는 관계를 푸는 것과
                없는 노드를 푸는 것은 호출자에게 같은 뜻이다.
        """
        # 1 검증·해제는 도메인 서비스가 한 트랜잭션으로 진다.
        self.node_service.unpair(node_id, aircon_id, now=self.clock())

        # 2 감사 — 해제 뒤여야 "풀렸다" 가 거짓이 되지 않는다.
        emit_node_pairing_audit(
            event="node_unpaired",
            message="노드 페어링 해제",
            admin=admin,
            aircon_id=aircon_id,
            node_id=node_id,
        )
