"""노드 페어링 서비스.

목적: 센서/제어 노드를 에어컨 슬롯에 붙이고(pair) 떼는(unpair) 동작을 담당.
핵심 책임:
  - validate_for_pairing: 노드 존재·타입 일치·에어컨 존재·같은 매장 소속·중복 페어링 여부를
    순서대로 판정해 잘못된 페어링을 원천 차단.
  - pair/unpair/unpair_slot: 저장소 상태(node.aircon_id) 변경을 포트 경유로 수행.
    (에어컨 폐기 시의 일괄 해제였던 `unpair_all` 은 원자 `AirconRepository.decommission`
     안으로 흡수됐다 — 노드 해제와 aircons DELETE 가 갈리면 그 틈이 FK 사고 창이다.)
주요 협력자:
  - 포트: NodeRepository (노드 조회 및 노드-에어컨 매핑 갱신) ·
    AirconRepository (페어링 대상 에어컨 존재 확인) · HubRepository (같은 매장 소속 확인).
  - 도메인: Node 모델.
  - 크로스커팅: AppException/DeviceErrorCode(에러 규약), 감사 로깅(_obs audit).
"""

import logging
from uuid import UUID

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device.node import Node
from app.core.domain.services.device.pairing_service import PairingService
from app.core.ports.repositories.aircon_repository import AirconRepository
from app.core.ports.repositories.hub_repository import HubRepository
from app.core.ports.repositories.node_repository import NodeRepository
from app.core.ports.repositories.store_scope import ANY_STORE

logger = logging.getLogger(__name__)


class NodeService:
    def __init__(
        self,
        node_repository: NodeRepository,
        aircon_repository: AirconRepository,
        hub_repository: HubRepository,
    ):
        self.node_repository = node_repository
        self.aircon_repository = aircon_repository
        self.hub_repository = hub_repository

    def validate_for_pairing(
        self,
        node_id: UUID,
        aircon_id: UUID,
        expected_type: str,
    ) -> Node:
        # 페어링 사전검증. 판정 규칙 자체는 PairingService(순수 도메인)가 소유하고,
        # 여기서는 저장소 조회(I/O)만 하며 조회 결과를 정책에 넘겨 판정시킨다.
        # 조회↔판정 인터리브 순서가 계약: 노드 존재/타입 확인 뒤라야 hub 조회가 안전하다.
        node = self.node_repository.find_node(node_id)
        PairingService.check_node(node, expected_type)

        # 레포 전체에서 유일한 정당 전역 조회다 — 노드→에어컨 역참조라 매장을 아직 모른다.
        # 경계는 바로 아래에서 친다: 찾은 aircon.store_id 로 hub 를 다시 조회한다.
        aircon = self.aircon_repository.find(aircon_id, store_id=ANY_STORE)
        # aircon이 없으면 hub 조회가 불가하므로 None을 넘긴다(정책이 AIRCON_NOT_FOUND 먼저 발동).
        # 타 매장 노드를 남의 에어컨에 붙이는 것을 hub 존재로 차단한다.
        hub = self.hub_repository.find(node.hub_id, store_id=aircon.store_id) if aircon is not None else None
        PairingService.check_placement(node, aircon, hub, aircon_id)

        return node

    def pair(self, node_id: UUID, aircon_id: UUID) -> None:
        self.node_repository.update_node_aircon(node_id, aircon_id)
        # 페어링은 되돌리기 어려운 매핑 변경이라 audit 로그그룹에 남긴다(누가 언제 어떤 매핑을 걸었나 추적용).
        logger.info(
            "노드 페어링",
            extra={
                "_obs": {
                    "event": "node_paired",
                    "log_group": "audit",
                    "payload": {
                        "node_id": str(node_id),
                        "aircon_id": str(aircon_id),
                    },
                }
            },
        )

    def unpair(self, node_id: UUID, aircon_id: UUID) -> None:
        node = self.node_repository.find_node(node_id)
        if node is None:
            raise AppException(DeviceErrorCode.NODE_NOT_FOUND)
        # '이 에어컨에 물려있지 않은' 노드를 떼려는 요청도 NOT_FOUND로 통일 처리.
        # (관계가 없으면 "떼어낼 대상 자체가 없다"고 보아 별도 에러코드를 두지 않음)
        # 판정은 노드가 진다 — 전에는 `pairing_service` 와 두 벌이었다(격자 §4).
        # `aircon_id=None` 이면 이전 코드(`node.aircon_id != aircon_id`)와 갈린다:
        # 미배정 노드를 None 으로 떼려는 호출이 전에는 통과했고 지금은 거부한다.
        # 지금 도달 불가다(유일 호출부인 라우터가 `aircon_id: UUID` 경로 파라미터를
        # 넘긴다). 거부하는 쪽이 옳다 — "아무 데도 안 물린 노드를 뗀다"는 뜻이 없다.
        if not node.is_paired_with(aircon_id):
            raise AppException(DeviceErrorCode.NODE_NOT_FOUND)
        self.node_repository.update_node_aircon(node_id, None)

    def unpair_slot(self, aircon_id: UUID, node_type: str) -> None:
        # 새 노드를 슬롯에 붙이기 전 기존 점유 노드를 비우는 용도. 슬롯이 이미 비어있으면 조용히 no-op.
        existing = self.node_repository.find_node_by_aircon_and_type(aircon_id, node_type)
        if existing is not None:
            self.node_repository.update_node_aircon(existing.id, None)

    def list_unassigned(self, store_id: UUID) -> list[Node]:
        return self.node_repository.find_unassigned_nodes(store_id)
