"""노드 페어링 해제 유스케이스."""

from datetime import datetime
from typing import Callable
from uuid import UUID

from app.common.clock import utc_now
from app.core.application.device.node.node_audit import emit_node_pairing_audit
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.domain.services.device.node_service import NodeService


class UnpairNodeFromAirconUsecase:
    """노드 페어링 해제 유즈케이스.

    실행 흐름:
        1. 대상 노드를 잠근다 — 없으면 NODE_NOT_FOUND 에러
        2. 잠근 행에서 복원한 노드의 aircon_id가 요청과 불일치하면 NODE_NOT_FOUND (소속 검증)
        3. 노드의 aircon_id를 NULL로 변경
       (1~3이 U 슬롯 한 트랜잭션이다 — 전에는 2와 3이 갈려 그 사이가 창이었다.)
    """

    def __init__(
        self,
        node_service: NodeService,
        clock: Callable[[], datetime] = utc_now,
    ):
        # 시각은 usecase 가 읽어 도메인으로 내려보낸다(선례: RegisterHubUsecase).
        # ⚠️ 아직 `nodes.updated_at` 에 닿지 않는다 — 그 컬럼은 DB 시계다(포트 docstring).
        self._node_service = node_service
        self._clock = clock

    def execute(self, *, admin: DashboardSession, node_id: UUID, aircon_id: UUID) -> None:
        # 검증·해제 로직 일체를 도메인 서비스에 위임 — 유스케이스는 절차 순서만 소유하고
        # 규칙(소속 불일치 시 NODE_NOT_FOUND로 은폐하는 판단)은 도메인에 둔다.
        # 1. 검증·해제는 도메인 서비스가 한 트랜잭션으로 진다.
        self._node_service.unpair(node_id, aircon_id, now=self._clock())
        # 2. 감사 — 해제 뒤여야 "풀렸다" 가 거짓이 되지 않는다.
        emit_node_pairing_audit(
            event="node_unpaired",
            message="노드 페어링 해제",
            admin=admin,
            aircon_id=aircon_id,
            node_id=node_id,
        )
