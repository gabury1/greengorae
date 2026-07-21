# ══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case (패키지 집합점)   [폴더: application/control]
# 왜 이 레이어인가: control 유스케이스 3종(제어상태 조회·오버라이드 관리·수동제어)을
#   패키지 공개 API로 모아 re-export 하는 __init__. 스스로는 로직/조율을 하지 않고,
#   application 레이어 안의 유스케이스 심볼을 한 진입점으로 노출하는 배럴(barrel) 역할.
# 의존 규칙: application은 자기 레이어(그리고 그 아래 ports·domain)만 참조. adapters·fastapi·sqlalchemy 직접 import 금지.
# 경계 점검: ✅ import 대상 3개가 모두 같은 application/control 패키지 내부 유스케이스뿐 — 어댑터/인프라/프레임워크 참조 없음.
# ═══════════════════════════════════════════════════════
"""control 유스케이스 패키지의 공개 진입점.

목적: 제어(control) 관련 애플리케이션 유스케이스들을 한곳에서 노출해
상위(주로 inbound 어댑터·DI 배선)가 개별 모듈 경로를 몰라도 되게 한다.
핵심 책임: 심볼 re-export만 — 인스턴스화·조율·I/O 없음.
주요 협력자: GetControlStatusUsecase(제어 상태 조회),
ManageOverrideUsecase(오버라이드 관리), ManualControlUsecase(수동 제어).
"""

from app.core.application.control.get_control_status_usecase import GetControlStatusUsecase
from app.core.application.control.manage_override_usecase import ManageOverrideUsecase
from app.core.application.control.manual_control_usecase import ManualControlUsecase

# __all__: `from ...control import *` 시 노출 심볼을 이 3개 유스케이스로 못박아
# 패키지의 공개 계약을 명시(내부 헬퍼가 새어나가지 않게).
__all__ = [
    "GetControlStatusUsecase",
    "ManageOverrideUsecase",
    "ManualControlUsecase",
]
