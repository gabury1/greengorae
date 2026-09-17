"""application · Usecase — 노드 여러 개를 한 에어컨의 슬롯에 붙인다.

대시보드가 고른 노드들을 한 에어컨에 배정하고, 붙인 것마다 누가 붙였는지 남긴다.

- 배치 규칙을 `PairingService.validate_batch` 로 먼저 거르고, 노드마다 검증 → 배정 →
  감사를 돌린다.
- 규칙을 짓지 않는다. 배치 규칙(빈 요청 거부·같은 타입 중복 거부)은 `PairingService`,
  개별 검증·배정은 `NodeService` 가 쥔다.
- 트랜잭션을 열지 않는다. 노드마다 `NodeService.pair`(원자 `claim_slot`) 한 호출에 맡긴다.
- `clock` 은 도메인으로 내려가지만 `nodes.updated_at` 에는 닿지 않는다 — 그 컬럼은
  리포트 경로(`announce`)와 같은 DB 시계를 유지한다
  (`ports/repositories/node_repository.py` 의 `claim_slot`·`update` docstring).
"""

from datetime import datetime
from typing import Callable
from uuid import UUID

from app.common.clock import utc_now
from app.core.application.device.node.node_audit import emit_node_pairing_audit
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.domain.models.device.values.node_pairing import NodePairing
from app.core.domain.services.device.node_service import NodeService
from app.core.domain.services.device.pairing_service import PairingService


class PairNodesWithAirconUsecase:
    """노드 여러 개를 한 에어컨의 슬롯에 붙이고, 붙인 것마다 누가 붙였는지 남긴다.

    배치 규칙(빈 요청 거부 · 같은 타입 중복 거부)의 정본은 `PairingService` 다 —
    여기서 판정하지 않는다.
    """

    def __init__(
        self,
        node_service: NodeService,
        pairing_service: PairingService,
        clock: Callable[[], datetime] = utc_now,
    ):
        # 시각은 usecase 가 읽어 도메인으로 내려보낸다(선례: AssignHubUsecase).
        self.node_service = node_service
        # 배치 규칙만 여기서 직접 묻는다 — 단건 판정은 `NodeService` 가 조회와 엮어 진다.
        self.pairing_service = pairing_service
        self.clock = clock

    def execute(self, *, admin: DashboardSession, aircon_id: UUID, pairings: list[NodePairing]) -> None:
        """배치 규칙을 판정한 뒤 노드를 하나씩 에어컨에 배정한다.

        1. 배치 규칙을 `PairingService.validate_batch` 에 맡긴다 — 빈 요청과 같은
           `node_type` 중복을 여기서 거른다(중복을 통과시키면 첫 배정이 조용히 풀린다).
        2. 노드마다 페어링 가능 여부를 검증한다(존재·타입 일치·같은 매장·미배정).
        3. 슬롯을 점유한다 — 기존 점유 노드 해제와 배정이 원자 `claim_slot` 안에서
           함께 일어난다. 갈리면 그 틈이 부분 유니크 위반 창이다.
        4. 붙인 것마다 감사 한 줄. 배치를 한 줄로 뭉치면 무엇이 붙었는지 사라진다.

        2가 3보다 먼저인 것이 계약이다 — 불가한 노드가 있으면 거기서 멈춘다.

        Args:
            admin: 배정하는 관리자. `member_id` 가 감사에 실린다.
            aircon_id: 배정 대상 에어컨.
            pairings: 붙일 노드들. **타입으로 온다** — 닫힌 어휘 밖 문자열이 도메인
                서비스까지 새지 않는다.
        """
        # 1 배치 규칙 판정(빈 요청 거부 + 동일 node_type 중복 거부)은 PairingService 가
        #   소유한다. 유스케이스는 정책 판정 → 배정 조율만 한다.
        self.pairing_service.validate_batch(pairings)

        # 2~4 노드마다 검증 → 배정 → 감사.
        #     순서가 계약이다: 반드시 validate(불가하면 여기서 중단) → pair.
        #     같은 타입 슬롯의 교체는 원자 `claim_slot` 안에서 한 트랜잭션이다.
        for pairing in pairings:
            self.node_service.validate_for_pairing(pairing.node_id, aircon_id, pairing.node_type)
            self.node_service.pair(pairing.node_id, aircon_id, now=self.clock())
            # 붙인 것마다 한 줄 — 배치를 한 줄로 뭉치면 무엇이 붙었는지 사라진다.
            emit_node_pairing_audit(
                event="node_paired",
                message="노드 페어링",
                admin=admin,
                aircon_id=aircon_id,
                node_id=pairing.node_id,
            )
