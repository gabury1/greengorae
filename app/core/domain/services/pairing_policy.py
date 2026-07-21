# ══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Domain · Service   [폴더: domain/services]
# 왜 이 레이어인가: "노드를 에어컨 슬롯에 붙일 수 있는가"라는 판정은 장비 페어링에 대한
#   순수 사업 규칙이다. 저장소·프레임워크를 건드리지 않고, 이미 조회된 엔티티(노드/에어컨/허브)와
#   요청 목록만 보고 위반이면 AppException을 던진다 — I/O도, 저장소 접근도 없다.
#   배치 규칙(빈 요청·동일 타입 중복)과 단건 규칙(존재·타입 일치·같은 매장·중복 페어링)이
#   원래 유스케이스와 NodeService에 갈려 있던 것을 이 한 곳으로 응집해, '페어링 가능 판정'의
#   단일 출처로 못박는다.
# 의존 규칙: domain은 안쪽 끝 — application/adapters/프레임워크를 절대 import 안 함.
#   (순수 값객체·도메인 모델과 크로스커팅 error 카탈로그만 참조)
# 경계 점검: ✅ import는 stdlib(uuid)·app.core.domain.models.device.Node(도메인 모델)·
#   app.common.error(크로스커팅 에러 규약)뿐. FastAPI·MQTT·DB·어댑터 참조 0, I/O 0.
#   저장소 조회는 호출자(NodeService)가 수행하고, 판정만 이 정책이 소유한다.
# ═══════════════════════════════════════════════════════
"""노드-에어컨 페어링 가능 판정 정책 (순수 도메인 서비스).

목적: 페어링 요청이 규칙을 위반하는지 판정한다. 저장소 조회는 호출자가 하고,
      이 정책은 조회 결과(엔티티)와 요청 목록만 보고 위반 시 AppException을 던진다.
핵심 규칙:
  - 배치(validate_batch): 최소 1개 노드 필요 + 한 요청에 동일 node_type 중복 금지.
      WHY 중복 금지: 같은 타입을 한 요청에 2개 넣으면 뒤 노드의 슬롯 교체가 앞 노드의
      방금 배정을 도로 풀어 '첫 배정이 소리 없이 사라지는' 버그가 난다 → 배정 전에 선차단.
  - 단건(check_node/check_placement): 존재 → 타입 일치 → 에어컨 존재 → 같은 매장 소속 →
      중복 페어링 여부. 검사 순서가 계약이며 각 단계가 서로 다른 에러코드를 내야
      호출자가 원인을 구분한다.
협력자: app.core.domain.models.device.Node(판정 대상), DashboardErrorCode(에러 규약).
"""

from uuid import UUID

from app.common.error import AppException, DashboardErrorCode
from app.core.domain.models.device import Node


class PairingPolicy:
    """페어링 가능 판정 규칙 (배치 + 단건). 순수 — I/O 없음."""

    @staticmethod
    def validate_batch(nodes: list[dict]) -> None:
        """배치 페어링 요청 규칙: 빈 요청 거부 + 동일 node_type 중복 거부.

        nodes: list of {node_type: str, node_id: UUID}
        """
        if not nodes:
            raise AppException(DashboardErrorCode.PAIR_EMPTY_REQUEST)
        seen_types: set[str] = set()
        for item in nodes:
            node_type = item["node_type"]
            if node_type in seen_types:
                raise AppException(DashboardErrorCode.PAIR_DUPLICATE_NODE_TYPE)
            seen_types.add(node_type)

    @staticmethod
    def check_node(node: Node | None, expected_type: str) -> None:
        """단건 규칙 앞단: 노드 존재 → 타입 일치. 위반 시 해당 에러코드로 중단."""
        if node is None:
            raise AppException(DashboardErrorCode.NODE_NOT_FOUND)
        # 예: 온도센서 슬롯에 제어노드를 붙이는 오배선을 막는다.
        if node.node_type != expected_type:
            raise AppException(DashboardErrorCode.NODE_TYPE_MISMATCH)

    @staticmethod
    def check_placement(node: Node, aircon, hub, aircon_id: UUID) -> None:
        """단건 규칙 뒷단: 에어컨 존재 → 같은 매장 소속(hub) → 중복 페어링 여부.

        aircon/hub는 호출자가 조회한 결과(없으면 None). aircon이 없으면 hub 조회 자체가
        불가하므로 호출자는 hub=None을 넘기며, 여기서 AIRCON_NOT_FOUND가 먼저 발동한다.
        """
        if aircon is None:
            raise AppException(DashboardErrorCode.AIRCON_NOT_FOUND)
        # 노드의 허브가 에어컨과 같은 매장(store_id)에 실제로 존재하는지로 '동일 매장' 소속을 검증.
        if hub is None:
            raise AppException(DashboardErrorCode.NODE_NOT_IN_STORE)
        # 이미 '다른' 에어컨에 물린 노드만 거절. 같은 에어컨으로의 재페어링은 멱등 허용(에러 아님).
        if node.aircon_id is not None and node.aircon_id != aircon_id:
            raise AppException(DashboardErrorCode.NODE_ALREADY_PAIRED)
