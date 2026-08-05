"""노드-에어컨 페어링 유스케이스 오케스트레이터."""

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
    """노드 페어링 유즈케이스.

    실행 흐름:
        1. 빈 요청 검증 (최소 1개 노드 필요)
        2. 동일 node_type 중복 요청 차단 (같은 타입 2개 요청 시 첫 배정이 풀리는 문제 방지)
        3. 각 노드에 대해:
           3-1. 페어링 가능 여부 검증 (존재 확인, 같은 매장 소속, 타입 일치, 미배정 상태)
           3-2. 슬롯 교체(기존 점유 노드 해제)와 배정 — 원자 `claim_slot` 안에서 함께 일어난다
    """

    def __init__(
        self,
        node_service: NodeService,
        clock: Callable[[], datetime] = utc_now,
    ):
        # 시각은 usecase 가 읽어 도메인으로 내려보낸다(선례: RegisterHubUsecase ·
        # CreateAirconUsecase). 도메인 서비스·엔티티는 시계를 모르고 `now` 를 받기만 한다.
        # ⚠️ 이 값은 아직 `nodes.updated_at` 에 **닿지 않는다** — 그 컬럼은 리포트
        # 경로(`announce`)와 같은 DB 시계여야 해서 저장소가 `now()` 를 찍는다
        # (`ports/repositories/node_repository.py` 의 `claim_slot`·`update` docstring).
        self._node_service = node_service
        self._clock = clock

    def execute(self, *, admin: DashboardSession, aircon_id: UUID, pairings: list[NodePairing]) -> None:
        """배치 규칙을 판정한 뒤 노드를 하나씩 에어컨에 배정한다.

        Args:
            admin: 배정하는 관리자. `member_id` 가 감사에 실린다.
            aircon_id: 배정 대상 에어컨.
            pairings: 붙일 노드들. **타입으로 온다** — 전에는 `list[dict]` 이라 닫힌 어휘
                밖 문자열이 도메인 서비스까지 그대로 갔다.
        """
        # 1~2. 배치 규칙 판정(빈 요청 거부 + 동일 node_type 중복 거부)은 PairingService가 소유.
        #    유스케이스는 정책 판정 → 배정 조율만 한다.
        PairingService.validate_batch(pairings)
        # 3. 각 노드에 대해 검증 → 배정
        #    순서가 계약: 반드시 validate(불가하면 여기서 중단) → pair.
        #    전에는 그 사이에 `unpair_slot`(기존 자리 비우기)이 별도 호출로 끼어 있었다 —
        #    같은 타입 슬롯의 교체는 이제 원자 `claim_slot` 안에서 한 트랜잭션으로 일어난다.
        for pairing in pairings:
            self._node_service.validate_for_pairing(pairing.node_id, aircon_id, pairing.node_type)
            self._node_service.pair(pairing.node_id, aircon_id, now=self._clock())
            # 붙인 것마다 한 줄 — 배치를 한 줄로 뭉치면 무엇이 붙었는지 사라진다.
            emit_node_pairing_audit(
                event="node_paired",
                message="노드 페어링",
                admin=admin,
                aircon_id=aircon_id,
                node_id=pairing.node_id,
            )
