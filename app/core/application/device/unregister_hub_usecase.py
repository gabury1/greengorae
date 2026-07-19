#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case   [폴더: application/device]
# 왜 이 레이어인가: "허브 등록 해제"라는 하나의 유스케이스를 조율한다.
#   자기 비즈니스 규칙(무엇을 지우고 어떻게 orphan을 막을지)은 갖지 않고
#   HubService(도메인 서비스)에 그 판단을 위임한 뒤 결과만 돌려준다.
#   직접 I/O 없이 도메인을 호출만 하므로 driving측과 도메인 사이의 조정자다.
# 의존 규칙: application → domain/ports 만 의존. adapters·fastapi·sqlalchemy 직접 import 금지.
# 경계 점검: ✅ import는 uuid(표준) + domain.services.HubService 뿐 —
#   인프라/프레임워크/어댑터 참조 0, 도메인만 바라봄. 규칙 준수.
#═══════════════════════════════════════════════════════
"""허브 등록 해제 유스케이스 (매장에서 허브를 분리).

목적: HTTP/스케줄 등 driving 어댑터가 "허브 하나를 매장에서 떼라"고 요청하면
      그 흐름을 HubService에 위임해 완결하고 해제된 노드 수를 반환한다.
핵심 책임: 유스케이스 경계 정의 + 도메인 서비스 호출의 얇은 래핑.
           실제 조회·NULL 해제·store 분리 규칙은 전부 도메인이 소유.
주요 협력자: app.core.domain.services.hub_service.HubService (도메인 서비스).
"""

from uuid import UUID
from app.core.domain.services.hub_service import HubService

class UnregisterHubUsecase:
    """허브 등록 해제 유즈케이스 (매장에서 허브 분리).

    실행 흐름:
        1. hub_id로 허브 조회 — 없으면 HUB_NOT_FOUND 에러
        2. 허브 소속 노드들의 aircon_id를 전부 NULL로 해제 (orphan 방지)
        3. 허브의 store_id를 NULL로 변경 (미등록 상태 복귀)
        4. 해제된 노드 수 반환
    """

    def __init__(self, hub_service: HubService):
        # 도메인 서비스를 주입받는다(구체 인프라가 아님) → 의존성 역전 유지
        self._hub_service = hub_service

    def execute(self, hub_id: UUID, store_id: UUID) -> int:
        """Returns number of unpaired nodes."""
        # 위 1~4단계는 전부 도메인 서비스가 수행. 유스케이스는 조율만 하고
        # 규칙을 재구현하지 않는다(비즈니스 로직 중복 방지가 이 레이어의 핵심).
        return self._hub_service.unregister(hub_id, store_id)
