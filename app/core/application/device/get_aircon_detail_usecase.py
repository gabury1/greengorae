#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case   [폴더: application/device]
# 왜 이 레이어인가: "에어컨 상세 조회"라는 단일 유스케이스를 조율한다. 자기 비즈니스 규칙은
#   없고(조회 결과를 그대로 반환), 도메인 서비스(AirconService)에 위임만 한다. I/O를 직접
#   하지 않고 서비스를 경유하며, 도메인 모델(AirconWithNodes)을 driving측으로 돌려준다.
#   → 규칙의 집이 아니라 driving(라우터)과 도메인 사이의 얇은 조정자이므로 Use Case.
# 의존 규칙: application → (ports·domain)만 허용. adapters/fastapi/sqlalchemy 직접 import 금지.
# 경계 점검: ✅ import가 domain.services / domain.models 뿐이고(구체 인프라·프레임워크 0),
#   AirconService라는 추상 협력자를 생성자 주입으로 받아 결합을 안쪽으로만 유지한다.
#═══════════════════════════════════════════════════════
"""에어컨 상세 조회 유스케이스 모듈.

목적: 특정 매장(store)의 특정 에어컨을 연결 노드까지 포함해 조회하는 단일 유스케이스 제공.
핵심 책임: 요청(store_id, aircon_id)을 도메인 서비스 호출로 번역하고 결과를 그대로 전달.
           존재 여부 판정/HTTP 상태 매핑은 하지 않는다(상위 라우터가 None→404 처리).
주요 협력자:
  - AirconService (domain.services): 실제 조회 로직을 담은 도메인 서비스. 생성자 주입.
  - AirconWithNodes (domain.models.composite): 반환 타입, 에어컨+연결 노드 합성 모델.
"""

from uuid import UUID
from typing import Optional
from app.core.domain.services.aircon_service import AirconService
from app.core.domain.models.composite import AirconWithNodes

class GetAirconDetailUsecase:
    """에어컨 상세 조회 유즈케이스.

    실행 흐름:
        1. store_id + aircon_id로 에어컨 조회 (연결 노드 포함)
        2. 없으면 None 반환 (라우터에서 404 처리)
    """

    def __init__(self, aircon_service: AirconService):
        self._aircon_service = aircon_service

    def execute(self, store_id: UUID, aircon_id: UUID) -> Optional[AirconWithNodes]:
        # 조회 결과를 가공 없이 반환 — 미존재(None) 시 상태코드 매핑은 유스케이스 책임이 아니라
        # driving 어댑터(라우터)의 몫이라 여기서 예외로 승격하지 않는다.
        # 1. 에어컨 + 연결 노드 조회 (없으면 None)
        return self._aircon_service.get_detail(store_id, aircon_id)
