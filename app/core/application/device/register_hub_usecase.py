#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case   [폴더: application/device]
# 왜 이 레이어인가: 미등록 허브를 매장에 배정하는 단일 유스케이스를 조율한다.
#   자기 검증/판정 규칙은 갖지 않고(존재검증·중복검증·배정은 HubService 도메인에 위임),
#   HubService라는 도메인 서비스만 잡고 execute 한 번을 흘려보내는 얇은 조정자다.
#   직접 I/O도 프레임워크 접촉도 없다 → driving측(어댑터)과 도메인 사이의 조정 지점.
# 의존 규칙: application → domain/ports 만. adapters·fastapi·sqlalchemy 직접 import 금지.
# 경계 점검: ✅ import는 app.core.domain.services.HubService와 app.core.domain.models.Hub 둘뿐 —
#   전부 domain 안쪽. 어댑터/인프라/프레임워크 참조 없음. 안(domain)만 바라봐 화살표 방향 준수.
#═══════════════════════════════════════════════════════
"""허브 등록 유스케이스 모듈.

목적: 외부에서 들어온 (MAC, store_id, name)을 받아 미등록 허브를 특정 매장에 배정한다.
핵심 책임: 유스케이스 진입점(execute) 하나를 노출하고, 실제 존재검증·중복검증·배정 로직은
    도메인 서비스에 위임 — 애플리케이션은 배선/조율만 담당한다.
주요 협력자:
    - HubService (domain service): register()로 조회·검증·store_id/name 갱신을 수행.
    - Hub (domain model): 배정 결과로 반환되는 순수 엔티티.
"""
from uuid import UUID
from app.core.domain.services.hub_service import HubService
from app.core.domain.models.device import Hub

class RegisterHubUsecase:
    """허브 등록 유즈케이스 (미등록 허브를 매장에 배정).

    실행 흐름:
        1. MAC으로 허브 조회 — 없으면 HUB_NOT_UNREGISTERED 에러
        2. 이미 다른 매장에 등록됐으면 HUB_ALREADY_REGISTERED 에러
        3. 허브의 store_id + name 업데이트 후 반환
    """

    def __init__(self, hub_service: HubService):
        self._hub_service = hub_service

    def execute(self, mac_address: str, store_id: UUID, name: str) -> Hub:
        # 검증(존재·미등록)과 배정을 한 도메인 호출로 위임 — 유스케이스는 규칙을 재현하지 않고
        # 도메인 서비스가 원자적으로 결정/반영하게 둔다(트랜잭션 경계·규칙이 한 곳에 모이도록).
        # 1~3. 허브 존재/미등록 검증 → 매장 배정
        return self._hub_service.register(mac_address, store_id, name)
