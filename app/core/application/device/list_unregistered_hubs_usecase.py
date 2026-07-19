#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case   [폴더: application/device]
# 왜 이 레이어인가: "미등록 허브 목록 조회"라는 단일 유스케이스를 완성한다. 자기만의
#   비즈니스 규칙은 갖지 않고, 주입받은 도메인 서비스(HubService)에 조회를 위임해
#   결과(list[Hub])를 호출자에게 돌려주는 얇은 조율자다. 직접 DB/MQTT를 만지지 않는다.
# 의존 규칙: application → domain(services·models)만 참조. adapters·fastapi·sqlalchemy 직접 import 금지.
# 경계 점검: ✅ import는 domain.services.HubService·domain.models.Hub 뿐 — 인프라/어댑터/프레임워크 참조 0.
#   생성자로 HubService를 주입받아(DI) 구체 저장소를 직접 알지 않으므로 의존성 역전도 지켜짐.
#═══════════════════════════════════════════════════════
"""미등록 허브 목록 조회 유스케이스.

목적: MQTT로 자동등록됐으나 아직 매장에 배정되지 않은(store_id=NULL) 허브를 조회한다.
핵심책임: HubService.list_unregistered() 호출을 유스케이스 한 건으로 감싸 반환만 한다
          — 규칙 판정·I/O·트랜잭션 관리는 하지 않는 순수 조율 계층.
주요 협력자: HubService(도메인 서비스, 실제 조회 로직 보유), Hub(도메인 모델, 반환 타입).
"""
from app.core.domain.services.hub_service import HubService
from app.core.domain.models.device import Hub

class ListUnregisteredHubsUsecase:
    """미등록 허브 목록 조회 유즈케이스.

    실행 흐름:
        1. store_id가 NULL인 허브 전체 조회 (MQTT로 자동등록됐지만 매장 미배정)
    """

    def __init__(self, hub_service: HubService):
        # 도메인 서비스를 주입 — 구체 리포지토리를 유스케이스가 직접 알지 않게 하는 지점
        self._hub_service = hub_service

    def execute(self) -> list[Hub]:
        # 1. 미등록(store_id=NULL) 허브 전체 조회 — 판정 없이 서비스 결과를 그대로 위임/반환
        return self._hub_service.list_unregistered()
