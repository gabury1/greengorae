"""노드-에어컨 페어링 유스케이스 오케스트레이터."""
from uuid import UUID
from app.core.domain.services.node_service import NodeService
from app.common.error import AppException, DashboardErrorCode

class PairNodesWithAirconUsecase:
    """노드 페어링 유즈케이스.

    실행 흐름:
        1. 빈 요청 검증 (최소 1개 노드 필요)
        2. 동일 node_type 중복 요청 차단 (같은 타입 2개 요청 시 첫 배정이 풀리는 문제 방지)
        3. 각 노드에 대해:
           3-1. 페어링 가능 여부 검증 (존재 확인, 같은 매장 소속, 타입 일치, 미배정 상태)
           3-2. 해당 에어컨의 같은 타입 슬롯에 기존 노드가 있으면 해제 (교체)
           3-3. 노드를 에어컨에 배정
    """

    def __init__(self, node_service: NodeService):
        self._node_service = node_service

    def execute(self, aircon_id: UUID, nodes: list[dict]) -> None:
        """nodes: list of {node_type: str, node_id: UUID}"""
        # 1. 빈 요청 검증
        if not nodes:
            raise AppException(DashboardErrorCode.PAIR_EMPTY_REQUEST)
        # 2. 동일 node_type 중복 요청 차단
        #    WHY: 같은 타입을 한 요청에 2개 넣으면, 뒤 노드의 unpair_slot이 앞 노드의 방금 배정을
        #    도로 해제해버려 '첫 배정이 소리 없이 풀리는' 버그가 난다. 그래서 배정 루프 전에 선차단.
        seen_types = set()
        for item in nodes:
            node_type = item["node_type"]
            if node_type in seen_types:
                raise AppException(DashboardErrorCode.NODE_TYPE_MISMATCH)
            seen_types.add(node_type)
        # 3. 각 노드에 대해 검증 → 슬롯 교체 → 배정
        #    순서가 계약: 반드시 validate(불가하면 여기서 중단) → unpair_slot(교체 위해 기존 자리 비움)
        #    → pair(새 노드 배정). unpair를 pair보다 먼저 둬야 같은 타입 슬롯이 교체로 동작한다.
        for item in nodes:
            node_type = item["node_type"]
            node_id = item["node_id"]
            # 3-1. 페어링 가능 여부 검증
            self._node_service.validate_for_pairing(node_id, aircon_id, node_type)
            # 3-2. 기존 슬롯 해제 (교체 지원)
            self._node_service.unpair_slot(aircon_id, node_type)
            # 3-3. 노드 배정
            self._node_service.pair(node_id, aircon_id)
