#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case   [폴더: application/device]
# 왜 이 레이어인가: 에어컨 부분수정이라는 하나의 유스케이스를 도메인 서비스에 위임해
#   '조율'만 한다. 스스로 검증·수정 규칙(매장 소속 확인, 부분 병합)을 갖지 않고
#   AirconService.update에 넘긴다 — 자기 비즈니스 규칙 없음, 직접 I/O 없음(포트/서비스 경유).
#   driving 어댑터(HTTP 등)와 도메인 사이의 얇은 조정자 역할이라 정확히 Use Case.
# 의존 규칙: application → (ports·domain)만. 어댑터·fastapi·sqlalchemy 직접 import 금지.
# 경계 점검: ✅ import는 domain.services.AirconService, domain.models.Aircon, 표준 uuid.UUID뿐.
#   인프라·프레임워크·어댑터 참조 0. 화살표가 안쪽(domain)으로만 향해 규칙 준수.
#═══════════════════════════════════════════════════════
"""에어컨 필드 수정 유스케이스.

목적: 특정 매장의 에어컨 엔티티 일부 필드를 수정하는 단일 유스케이스를 노출.
핵심책임: 요청(store_id·aircon_id·fields)을 도메인 서비스 호출로 번역·위임하고
    결과 Aircon을 그대로 반환. 검증·병합 규칙은 보유하지 않음(도메인에 위임).
주요 협력자:
    - AirconService (domain.services): 매장 소속 검증 + 부분 수정 수행.
    - Aircon (domain.models): 반환되는 순수 엔티티.
"""
from uuid import UUID
from app.core.domain.services.aircon_service import AirconService
from app.core.domain.models.device import Aircon

class UpdateAirconUsecase:
    """에어컨 필드 수정 유즈케이스.

    실행 흐름:
        1. 매장 소속 검증 (AirconService.update 내부의 find_aircon)
        2. 제공된 필드만 부분 수정 후 반환
    """

    def __init__(self, aircon_service: AirconService):
        # 도메인 서비스를 생성자 주입 — 유스케이스는 구현 세부를 모르고 계약에만 의존.
        self._aircon_service = aircon_service

    def execute(self, store_id: UUID, aircon_id: UUID, fields: dict) -> Aircon:
        # 조율 지점: 소속 검증·부분병합 규칙 전부 도메인 서비스로 위임(여기선 판단 없음).
        return self._aircon_service.update(store_id, aircon_id, fields)
