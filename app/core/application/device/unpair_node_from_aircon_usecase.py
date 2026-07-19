#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case   [폴더: application/device]
# 왜 이 레이어인가: "노드↔에어컨 페어링 해제"라는 단일 유스케이스를 완성하는 조율자다.
#   자기 비즈니스 규칙(소속 검증·NULL 배정)을 직접 갖지 않고 도메인 서비스(NodeService.unpair)에
#   위임하며, DB·MQTT 같은 I/O도 직접 하지 않는다. driving(어댑터)과 도메인 사이의 얇은 조정층.
# 의존 규칙: application → domain/ports 만 참조. adapters·fastapi·sqlalchemy 직접 import 금지.
# 경계 점검: ✅ import는 uuid(표준)와 domain.services.NodeService 뿐 — 인프라·프레임워크 참조 0,
#   구체 어댑터를 직접 쓰지 않고 도메인 서비스 경계를 통해서만 상태를 바꾼다(방향 안→더 안 준수).
#═══════════════════════════════════════════════════════
"""노드 페어링 해제 유스케이스.

목적: 특정 노드를 특정 에어컨에서 떼어내는 단일 유스케이스를 제공한다.
핵심 책임: 요청을 받아 도메인 서비스에 위임하는 조율만 담당 — 규칙 판정·저장은 도메인 몫.
주요 협력자: NodeService(도메인 서비스) — 노드 조회, 소속 검증, aircon_id NULL화까지 수행.
"""

from uuid import UUID
from app.core.domain.services.node_service import NodeService

class UnpairNodeFromAirconUsecase:
    """노드 페어링 해제 유즈케이스.

    실행 흐름:
        1. 노드 조회 — 없으면 NODE_NOT_FOUND 에러
        2. 노드의 aircon_id가 요청과 불일치하면 NODE_NOT_FOUND 에러 (소속 검증)
        3. 노드의 aircon_id를 NULL로 변경
    """

    def __init__(self, node_service: NodeService):
        self._node_service = node_service

    def execute(self, node_id: UUID, aircon_id: UUID) -> None:
        # 검증·해제 로직 일체를 도메인 서비스에 위임 — 유스케이스는 절차 순서만 소유하고
        # 규칙(소속 불일치 시 NODE_NOT_FOUND로 은폐하는 판단)은 도메인에 둔다.
        self._node_service.unpair(node_id, aircon_id)
