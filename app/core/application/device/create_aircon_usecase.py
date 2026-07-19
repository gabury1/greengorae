#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case   [폴더: application/device]
# 왜 이 레이어인가: 에어컨 '등록'이라는 단일 유스케이스를 완성하는 조율자다.
#   store 검증+생성이라는 실제 비즈니스 규칙은 직접 갖지 않고 AirconService(도메인)에
#   위임하고, 자신은 호출 순서 조율과 감사(audit) 로그 발행만 담당한다.
#   HTTP/DB 같은 직접 I/O 없음 — 도메인 서비스 경유로만 바깥과 만난다.
# 의존 규칙: application → (ports·domain)만. adapters·fastapi·sqlalchemy 직접 import 금지, 안쪽만 바라본다.
# 경계 점검: ✅ import는 domain.services.AirconService와 domain.models.Aircon 뿐 —
#   어댑터/프레임워크 참조 0, 구체 인프라를 포트 없이 직접 만지지 않는다.
#   (logging은 크로스커팅 표준 로거라 레이어 위반 아님.)
#═══════════════════════════════════════════════════════
"""에어컨 등록 유스케이스.

목적: 새 에어컨 장비를 시스템에 등록하는 하나의 유스케이스를 조율한다.
핵심 책임:
  - 입력(store_id·name·brand·protocol·rated_kw 등)을 도메인 서비스에 넘겨 생성 위임
  - 생성 결과를 감사 로그(audit)로 남겨 관측(observability) 확보
협력자:
  - AirconService (domain.services): store 존재 검증 + Aircon 생성 규칙 보유
  - Aircon (domain.models): 반환되는 순수 엔티티
비즈니스 규칙 자체는 여기 없다 — 전부 도메인 서비스에 있고, 이 파일은 순서 조율자다.
"""

import logging
from uuid import UUID
from decimal import Decimal
from typing import Optional
from app.core.domain.services.aircon_service import AirconService
from app.core.domain.models.device import Aircon

logger = logging.getLogger(__name__)

class CreateAirconUsecase:
    """에어컨 등록 유즈케이스.

    실행 흐름:
        1. store_id 존재 여부 검증 (AirconService 내부)
        2. 에어컨 레코드 생성 후 반환
    """

    def __init__(self, aircon_service: AirconService):
        # 도메인 서비스를 주입받음(구체 리포지토리가 아니라 서비스 추상에 의존) → 조율만.
        self._aircon_service = aircon_service

    def execute(self, store_id: UUID, name: str, brand: str, protocol: str, rated_kw: Decimal, model: Optional[str] = None, install_location: Optional[str] = None) -> Aircon:
        # 1. store 존재 검증 + 2. 에어컨 생성
        aircon = self._aircon_service.create(store_id, name, brand, protocol, rated_kw, model, install_location)
        # 생성 성공 후에만 감사 로그 발행 — 실패 시 예외로 여기 도달 못하므로 "등록됨"의 진실성 보장.
        # _obs/log_group=audit 구조로 남겨 누가 어떤 장비를 등록했는지 추적 가능하게 한다.
        logger.info(
            "에어컨 등록",
            extra={"_obs": {
                "event": "aircon_created",
                "log_group": "audit",
                "payload": {
                    "store_id": str(aircon.store_id),
                    "aircon_id": str(aircon.id),
                    "brand": aircon.brand,
                    "protocol": aircon.protocol,
                },
            }},
        )
        return aircon
