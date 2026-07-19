#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case   [폴더: application/device]
# 왜 이 레이어인가: "매장의 에어컨+노드 목록 조회"라는 단일 유스케이스를 조율만 한다.
#   자체 비즈니스 규칙 없이 store_id를 받아 도메인 서비스(AirconService)에 위임하고
#   도메인 모델(AirconWithNodes)을 그대로 돌려준다 — driving측과 도메인 사이의 얇은 조정자.
# 의존 규칙: application → (ports · domain)만. 어댑터/fastapi/sqlalchemy 직접 import 금지, I/O는 포트 경유.
# 경계 점검: ✅ import가 domain.services / domain.models 뿐이고 어댑터·프레임워크·인프라 참조 0.
#   AirconService를 통해 조회하므로 구체 저장소를 직접 만지지 않는다(안→바깥 화살표 준수).
#═══════════════════════════════════════════════════════
"""매장별 에어컨 목록(각 에어컨의 연결 노드 포함) 조회 유스케이스.

핵심 책임:
    - store_id 하나를 입력으로 받아 그 매장에 속한 에어컨 전체를 노드까지 묶어 반환.
    - 조회 결과 가공/판정 없음 — 도메인 서비스 호출을 감싸는 최소 조정 레이어.

주요 협력자:
    - AirconService (도메인 서비스): 실제 조회 규칙/집계를 수행.
    - AirconWithNodes (도메인 모델): 에어컨과 그 하위 노드를 담는 반환 값객체.
"""
from uuid import UUID
from app.core.domain.services.aircon_service import AirconService
from app.core.domain.models.composite import AirconWithNodes

class ListAirconsWithNodesUsecase:
    """매장별 에어컨 목록 조회 유즈케이스.

    실행 흐름:
        1. store_id로 해당 매장의 모든 에어컨 조회 (각 에어컨에 연결된 노드 포함)
    """

    def __init__(self, aircon_service: AirconService):
        # 도메인 서비스를 주입받아 보관(직접 저장소를 만들지 않음) — 의존성 역전 유지.
        self._aircon_service = aircon_service

    def execute(self, store_id: UUID) -> list[AirconWithNodes]:
        # 1. 매장 에어컨 전체 조회 (노드 포함)
        return self._aircon_service.list_by_store(store_id)
