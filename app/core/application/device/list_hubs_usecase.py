#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case   [폴더: application/device]
# 왜 이 레이어인가: HTTP/DB 같은 I/O를 직접 하지 않고, "매장 소속 허브 목록 조회"라는
#   하나의 유스케이스를 도메인 서비스(HubService)에 위임해 조율만 한다. 자기 비즈니스
#   규칙(어떤 허브가 유효한지 등)은 갖지 않고 domain으로 넘긴다 → driving측과 도메인 사이 조정자.
# 의존 규칙: application → (ports · domain)만 import. 어댑터/FastAPI/SQLAlchemy 직접 import 금지.
# 경계 점검: ✅ import는 domain.services.hub_service, domain.models.device, uuid 뿐 —
#   인프라/프레임워크/어댑터 참조 0. 저장소 접근은 HubService 내부의 포트를 통해 이뤄지고
#   이 파일은 구체 클래스를 직접 만지지 않는다.
#═══════════════════════════════════════════════════════
"""매장별 허브 목록 조회 유스케이스.

목적: 주어진 store_id에 등록된 허브 엔티티 리스트를 반환한다.
핵심 책임: 도메인 서비스 호출 조율만 담당(입력 store_id 전달 → 결과 그대로 반환).
주요 협력자:
    - HubService (domain.services): 실제 조회 규칙/저장소 접근을 캡슐화한 도메인 서비스.
    - Hub (domain.models): 반환 타입인 순수 도메인 엔티티.
    - 생성자 주입으로 HubService를 받아, 어떤 구현이 꽂히든 유스케이스는 불변.
"""
from uuid import UUID
from app.core.domain.services.hub_service import HubService
from app.core.domain.models.device import Hub

class ListHubsUsecase:
    """매장별 허브 목록 조회 유즈케이스.

    실행 흐름:
        1. store_id로 해당 매장에 등록된 모든 허브 조회
    """

    def __init__(self, hub_service: HubService):
        # 도메인 서비스를 주입받아 보관 — 구체 저장소를 몰라도 되게(의존성 역전).
        self._hub_service = hub_service

    def execute(self, store_id: UUID) -> list[Hub]:
        # 1. 매장 소속 허브 전체 조회 — 규칙 판단 없이 도메인 서비스에 그대로 위임.
        return self._hub_service.list_by_store(store_id)
