#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case   [폴더: application/device]
# 왜 이 레이어인가: 에어컨 삭제라는 하나의 유스케이스를 완성하려고 두 도메인 서비스
#   (AirconService·NodeService)를 순서대로 조율한다 — 소속검증→노드해제→삭제→집계.
#   자기만의 비즈니스 규칙은 없고(판정은 서비스에 위임), DB·MQTT를 직접 만지지 않고
#   서비스 경유로만 부작용을 일으킨다. 딱 driving측과 도메인 사이의 조정자 역할.
# 의존 규칙: application → (ports·domain)만. adapters·fastapi·sqlalchemy 직접 import 금지.
# 경계 점검: ✅ import는 domain.services 두 개와 app.common.error(크로스커팅 에러)뿐 —
#   어댑터/프레임워크/구체 인프라 참조 0. 안쪽(도메인)만 바라보므로 화살표 방향 준수.
#   (참고: 도메인 서비스를 포트가 아닌 구상 타입으로 받지만, 이는 인프라가 아닌
#    순수 도메인이라 의존성 역전 대상이 아님 — 규칙 위반 아님.)
#═══════════════════════════════════════════════════════
"""에어컨 삭제 유스케이스.

목적: 특정 매장의 에어컨 한 대를 안전하게 제거하고, 그에 딸린 노드 배정을 정리한다.
핵심 책임:
  - 삭제 대상이 요청 매장에 실제로 속하는지 확인해 크로스 테넌트 삭제를 차단
  - 삭제 전 배정 노드를 모두 해제하고(고아 참조 방지), 그 수를 호출자에게 알림
협력자:
  - AirconService (도메인): get_detail 소속검증 · delete 하드삭제
  - NodeService  (도메인): unpair_all 로 aircon_id 배정 해제
  - app.common.error (크로스커팅): 검증 실패 시 AppException/DashboardErrorCode
"""
from uuid import UUID
from app.core.domain.services.aircon_service import AirconService
from app.core.domain.services.node_service import NodeService

class DeleteAirconUsecase:
    """에어컨 삭제 유즈케이스.

    실행 흐름:
        1. 해당 store에 에어컨이 실제로 존재하는지 검증 (크로스 테넌트 방지)
        2. 에어컨에 배정된 모든 노드의 aircon_id를 NULL로 해제
        3. 에어컨 레코드를 hard delete
        4. 해제된 노드 수를 반환
    """

    def __init__(self, node_service: NodeService, aircon_service: AirconService):
        self._node_service = node_service
        self._aircon_service = aircon_service

    def execute(self, store_id: UUID, aircon_id: UUID) -> int:
        """Returns number of unpaired nodes."""
        # store_id를 조회 조건에 함께 넘겨, 남의 매장 에어컨 삭제 시도를 여기서 차단
        # (get_detail이 None이면 이 매장 소유가 아니거나 존재하지 않음 → 삭제 진행 안 함)
        # 1. 매장 소속 검증 (크로스 테넌트 방지)
        detail = self._aircon_service.get_detail(store_id, aircon_id)
        if detail is None:
            # 에러 심볼을 함수 지역에서 import — 핵심 협력자가 아닌 예외 경로라 상단 오염 회피
            from app.common.error import AppException, DashboardErrorCode
            raise AppException(DashboardErrorCode.AIRCON_NOT_FOUND)
        # 삭제(3)보다 노드 해제(2)를 먼저 — 에어컨 삭제 후엔 aircon_id로 노드를 못 찾아
        # 고아 참조가 남을 수 있으므로 순서가 곧 정합성 보장
        # 2. 에어컨에 배정된 모든 노드 해제
        count = self._node_service.unpair_all(aircon_id)
        # 3. 에어컨 삭제
        self._aircon_service.delete(store_id, aircon_id)
        # 4. 해제된 노드 수 반환
        return count
