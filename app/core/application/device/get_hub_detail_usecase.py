#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case   [폴더: application/device]
# 왜 이 레이어인가: (store_id, hub_id) 입력을 받아 도메인 서비스(HubService)에 조회를
#   위임하고 결과(HubWithNodes | None)를 그대로 돌려주는 단일 유스케이스 조율자다.
#   자기만의 비즈니스 규칙(무엇을 유효한 허브로 볼지 등)은 갖지 않고, 직접 I/O도
#   하지 않으며 오직 도메인 서비스 호출로만 흐름을 엮는다 — 전형적인 조정자 역할.
# 의존 규칙: application → domain/ports 만 import. adapters·fastapi·sqlalchemy 직접 참조 금지.
# 경계 점검: ✅ import는 domain.services.HubService, domain.models.composite.HubWithNodes 뿐.
#   어댑터/프레임워크/인프라 참조 0, 규칙 흐름을 도메인 서비스에 위임 → 경계 준수.
#═══════════════════════════════════════════════════════
"""허브 상세 조회 유스케이스.

목적: 매장(store) 범위 안에서 특정 허브 하나를 소속 노드 목록과 함께 조회한다.
핵심 책임: 입력 식별자(store_id, hub_id)를 도메인 서비스로 넘겨 조율만 담당하고,
    조회 실패(미존재)는 None 그대로 상위(라우터)로 흘려보내 404 판단을 위임한다.
주요 협력자:
    - HubService (domain service): 실제 조회 규칙/집계를 수행.
    - HubWithNodes (domain composite model): 허브 + 노드 묶음 반환 타입.
"""

from uuid import UUID
from typing import Optional
from app.core.domain.services.hub_service import HubService
from app.core.domain.models.composite import HubWithNodes

class GetHubDetailUsecase:
    """허브 상세 조회 유즈케이스.

    실행 흐름:
        1. store_id + hub_id로 허브 조회 (소속 노드 목록 포함)
        2. 없으면 None 반환 (라우터에서 404 처리)
    """

    def __init__(self, hub_service: HubService):
        self._hub_service = hub_service

    def execute(self, store_id: UUID, hub_id: UUID) -> Optional[HubWithNodes]:
        # store_id를 함께 넘겨 매장 경계 밖 허브 조회를 원천 차단(테넌시 격리).
        # 미존재는 예외 대신 None으로 흘려 상위에서 404로 변환하게 둔다.
        return self._hub_service.get_detail(store_id, hub_id)
