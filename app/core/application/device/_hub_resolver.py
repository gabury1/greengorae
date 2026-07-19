#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case (공용 헬퍼)   [폴더: application/device]
# 왜 이 레이어인가: hub 식별자(UUID/MAC)를 MQTT 토픽용 MAC으로 '해석'하는 조율 로직.
#   자체 비즈니스 규칙(요금·판정 등)은 없고, 도메인 서비스(HubService.get_by_id)를 호출해
#   조회 결과를 유스케이스가 쓸 형태로 번역한다. 직접 DB/MQTT I/O는 안 하고 도메인 경유 —
#   전형적인 driving측과 도메인 사이 조정자 역할이라 Application이다.
# 의존 규칙: application → (ports·domain·common)만. 어댑터/fastapi/sqlalchemy 직접 import 금지.
# 경계 점검: ✅ import는 app.common.error(크로스커팅)와 app.core.domain.services.hub_service(도메인)뿐.
#   조회는 HubService에 위임하고 자신은 어떤 인프라 구체클래스도 직접 참조하지 않아 화살표가 안으로만 향한다.
#═══════════════════════════════════════════════════════
"""device 계열 usecase 공용 — hub 식별자(UUID 또는 MAC)를 MQTT 토픽용 MAC으로 해석.

MQTT 토픽은 tempio/{hub_mac}/commands — UUID로 발행하면 허브가 구독하지 않아 유실된다.
FE는 hub UUID를 보내므로 서버가 MAC으로 해석해야 한다(auto/manual 제어 경로와 동일 규칙).

핵심책임: 문자열 hub_id의 형식을 판별해 UUID면 도메인 조회로 MAC을 얻고, 아니면 이미 MAC으로 간주.
주요 협력자: HubService(도메인 서비스, DB 조회 위임), AppException/DeviceErrorCode(공용 에러 계약).
"""
from uuid import UUID

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.services.hub_service import HubService


def resolve_hub_mac(hub_service: HubService, hub_id: str) -> str:
    """UUID면 DB 조회로 MAC 변환, UUID 아니면 MAC으로 간주해 그대로 반환."""
    # UUID 파싱 성공/실패를 형식 판별기로 사용 — 실패(ValueError)면 MAC 형식 문자열로 취급해
    # DB 조회 없이 그대로 통과시킨다(허브가 이미 MAC을 보낸 경로 지원).
    try:
        hub_uuid = UUID(hub_id)
    except ValueError:
        return hub_id  # 이미 MAC 형식
    hub = hub_service.get_by_id(hub_uuid)
    if hub is None:
        # 유효한 UUID지만 매핑 없음 = 도메인 에러로 승격(호출측 유스케이스가 일관된 에러 처리).
        raise AppException(DeviceErrorCode.HUB_NOT_FOUND)
    return hub.mac_address
