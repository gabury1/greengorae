"""domain · Service — 페어링 요청이 규칙을 어기는가만 판정한다. I/O 없음.

노드-에어컨 페어링 가능 판정의 정본이다. 저장소 조회는 호출자(`NodeService`)가 하고, 여기는
조회 결과(엔티티)와 요청 목록만 보고 위반이면 AppException 을 던진다. 판정에 노드·에어컨·허브
세 엔티티가 함께 필요하고 배치 규칙은 **요청 목록 전체**를 봐야 답이 나오므로, 어느 한
엔티티에도 담기지 않는다. 부작용은 없다 — 예외를 던지거나 조용히 통과할 뿐이다.

- validate_batch: 최소 1개 필요 + 한 요청에 동일 node_type 중복 금지. 같은 타입이 둘 오면
  뒤엣것의 슬롯 교체가 앞엣것의 방금 배정을 도로 풀어 **첫 배정이 소리 없이 사라진다** —
  에어컨 한 대는 타입별 슬롯이 하나씩이라서다. 배정 전에 선차단한다.
- check_node / check_placement: 존재 → 타입 일치 → 에어컨 존재 → 같은 매장 소속 → 중복
  페어링. **검사 순서가 계약**이고, 각 단계가 서로 다른 에러코드를 내야 호출자가 원인을
  구분한다.
- 값 판정 자체는 `Node` 엔티티에 물어본다(`is_type`·`is_paired`·`is_paired_with`) —
  여기서 다시 지으면 `NodeService.unpair` 와 두 벌이 된다.

주요 협력자
- `Node`(엔티티): 판정 대상이자 타입·페어링 여부 판정의 정본.
- `NodePairing`(Vo) · `NodeType`(Enum): 배치 요청의 어휘.
- `AppException` / `DeviceErrorCode`: 위반을 표준 에러코드로 표현.
"""

from uuid import UUID

from app.core.domain.models.device.enums.node_type import NodeType
from app.core.domain.models.device.values.node_pairing import NodePairing
from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device.node import Node


class PairingService:
    """페어링 가능 판정 규칙 (배치 + 단건). 순수 — I/O 없음."""

    @staticmethod
    def validate_batch(pairings: list[NodePairing]) -> None:
        """배치 페어링 요청 규칙: 빈 요청 거부 + 동일 node_type 중복 거부.

        같은 타입이 한 요청에 둘 오면 뒤엣것이 앞엣것을 밀어낸다 — 에어컨 한 대는 타입별로
        슬롯이 하나씩이라, 그대로 두면 첫 배정이 조용히 풀린다.
        """
        if not pairings:
            raise AppException(DeviceErrorCode.PAIR_EMPTY_REQUEST)
        seen_types: set[NodeType] = set()
        for pairing in pairings:
            if pairing.node_type in seen_types:
                raise AppException(DeviceErrorCode.PAIR_DUPLICATE_NODE_TYPE)
            seen_types.add(pairing.node_type)

    @staticmethod
    def check_node(node: Node | None, expected_type: str) -> None:
        """단건 규칙 앞단: 노드 존재 → 타입 일치. 위반 시 해당 에러코드로 중단."""
        if node is None:
            raise AppException(DeviceErrorCode.NODE_NOT_FOUND)
        # 예: 온도센서 슬롯에 제어노드를 붙이는 오배선을 막는다. 판정은 노드가 진다.
        if not node.is_type(expected_type):
            raise AppException(DeviceErrorCode.NODE_TYPE_MISMATCH)

    @staticmethod
    def check_placement(node: Node, aircon, hub, aircon_id: UUID) -> None:
        """단건 규칙 뒷단: 에어컨 존재 → 같은 매장 소속(hub) → 중복 페어링 여부.

        aircon/hub는 호출자가 조회한 결과(없으면 None). aircon이 없으면 hub 조회 자체가
        불가하므로 호출자는 hub=None을 넘기며, 여기서 AIRCON_NOT_FOUND가 먼저 발동한다.
        """
        if aircon is None:
            raise AppException(DeviceErrorCode.AIRCON_NOT_FOUND)
        # 노드의 허브가 에어컨과 같은 매장(store_id)에 실제로 존재하는지로 '동일 매장' 소속을 검증.
        if hub is None:
            raise AppException(DeviceErrorCode.NODE_NOT_IN_STORE)
        # 이미 '다른' 에어컨에 물린 노드만 거절. 같은 에어컨으로의 재페어링은 멱등 허용(에러 아님).
        # 판정은 노드가 진다 — `NodeService.unpair` 와 두 벌로 갈리지 않게(격자 §4).
        if node.is_paired() and not node.is_paired_with(aircon_id):
            raise AppException(DeviceErrorCode.NODE_ALREADY_PAIRED)
