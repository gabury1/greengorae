"""노드 페어링 해제 유스케이스."""

from datetime import datetime
from typing import Callable
from uuid import UUID

from app.common.clock import utc_now
from app.core.application.device.node.node_audit import emit_node_pairing_audit
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.domain.services.device.node_service import NodeService


class UnpairNodeFromAirconUsecase:
    """노드 하나를 에어컨에서 떼고, 누가 뗐는지 남긴다.

    소속 판정(`Node.is_paired_with`)과 해제가 저장소 U 슬롯의 한 트랜잭션 안에 있다 —
    전에는 읽어 판정한 뒤 별도 트랜잭션으로 풀었고, 그 사이에 노드가 다른 에어컨으로
    옮겨가면 **엉뚱한 페어링을 푸는** 창이었다.
    """

    def __init__(
        self,
        node_service: NodeService,
        clock: Callable[[], datetime] = utc_now,
    ):
        # 시각은 usecase 가 읽어 도메인으로 내려보낸다(선례: RegisterHubUsecase).
        # NOTE 아직 `nodes.updated_at` 에 닿지 않는다 — 그 컬럼은 DB 시계다(포트 docstring).
        self._node_service = node_service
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
        self._node_service.unpair(node_id, aircon_id, now=self.clock())

        # 2 감사 — 해제 뒤여야 "풀렸다" 가 거짓이 되지 않는다.
        emit_node_pairing_audit(
            event="node_unpaired",
            message="노드 페어링 해제",
            admin=admin,
            aircon_id=aircon_id,
            node_id=node_id,
        )
