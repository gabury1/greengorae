#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case   [폴더: application/device]
# 왜 이 레이어인가: "특정 매장의 미배정 노드 목록 조회"라는 하나의 유스케이스를
#   NodeService(도메인 서비스)에 위임해 조율만 한다. 자체 비즈니스 규칙(무엇이
#   미배정인가)은 갖지 않고, DB 접근도 직접 하지 않으며 도메인 계층을 통해서만
#   결과를 얻어 driving 어댑터에 돌려준다 — 전형적인 조정자 역할.
# 의존 규칙: application → domain/ports 만. 어댑터·fastapi·sqlalchemy 직접 import 금지.
# 경계 점검: ✅ import는 domain.services.NodeService, domain.models.device.Node, 표준 uuid뿐.
#   인프라·프레임워크·어댑터 참조 없음. 실제 조회는 주입된 node_service 경유(포트/도메인 내부에서
#   저장소 추상화를 다룸)라 여기선 구체 인프라를 직접 만지지 않는다.
#═══════════════════════════════════════════════════════
"""미배정 노드 목록 조회 유스케이스.

목적: 한 매장에 속한 허브의 노드들 중 아직 에어컨에 배정되지 않은(aircon_id NULL)
      노드만 골라 반환한다. 배정 화면에서 "붙일 수 있는 노드 후보"를 뽑는 데 쓰인다.
핵심 책임: 유스케이스 조율 — 입력(store_id)을 받아 도메인 서비스에 위임하고 결과 전달.
주요 협력자:
    - NodeService (domain.services): 미배정 판정·조회 로직을 담은 도메인 서비스.
    - Node (domain.models.device): 반환되는 순수 도메인 엔티티.
"""
from uuid import UUID
from app.core.domain.services.node_service import NodeService
from app.core.domain.models.device import Node

class ListUnassignedNodesUsecase:
    """미배정 노드 목록 조회 유즈케이스.

    실행 흐름:
        1. store_id 소속 허브의 노드 중 aircon_id가 NULL인 것만 조회
    """

    def __init__(self, node_service: NodeService):
        # 도메인 서비스를 생성자 주입 — 구체 저장소가 아닌 서비스에 의존해 결합 최소화.
        self._node_service = node_service

    def execute(self, store_id: UUID) -> list[Node]:
        # 1. 해당 매장의 미배정 노드 조회 — 판정 규칙은 서비스에 있고 여기선 호출만 위임.
        return self._node_service.list_unassigned(store_id)
