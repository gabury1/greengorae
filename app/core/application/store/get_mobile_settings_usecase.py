#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case   [폴더: application/store]
# 왜 이 레이어인가: 모바일 설정 조회 유스케이스를 '조율'만 한다. 자체 비즈니스 규칙 없이
#   SensorRepository 포트로 store_id 기준 설정을 읽고, 없으면 도메인 에러코드로 실패를 알린다.
#   직접 DB/HTTP를 만지지 않고 포트에 위임하므로 driving측(라우터)과 인프라 사이 조정자 역할.
# 의존 규칙: application → ports·domain·common 만 허용. adapters/fastapi/sqlalchemy 직접 import 금지.
# 경계 점검: ✅ import가 common.error(크로스커팅)·ports.repository(포트 계약)·application 내부(CurrentSession)뿐이라
#   구체 인프라(sqlalchemy·requests 등) 참조 0. 저장소는 SensorRepository 인터페이스로만 접근 → 의존성 역전 준수.
#═══════════════════════════════════════════════════════
"""모바일 설정 조회 유스케이스.

목적: 인증 세션의 store_id에 해당하는 모바일 설정을 반환한다.
핵심 책임: 조회 위임 + 부재 시 실패 신호(도메인 에러) 변환. 규칙 판정은 하지 않는다.
주요 협력자:
  - SensorRepository (포트): get_mobile_settings 로 실제 저장소 조회를 위임.
  - CurrentSession (application): 어느 매장 컨텍스트인지(store_id) 제공.
  - AppException / MobileErrorCode (common): 설정 부재를 상위로 전달할 에러 표현.
"""

from app.common.error import AppException, MobileErrorCode
from app.core.application.auth.current_session import CurrentSession
from app.core.ports.repository import SensorRepository


class GetMobileSettingsUsecase:
    def __init__(self, repo: SensorRepository):
        # 구체 저장소가 아닌 포트 타입으로 주입받아 인프라 교체에 열려 있음.
        self.repo = repo

    def execute(self, session: CurrentSession):
        settings = self.repo.get_mobile_settings(session.store_id)
        # None = 해당 매장 설정 미존재. 유스케이스 경계에서 도메인 에러로 승격해
        # 어댑터가 알아서 상태코드로 번역하게 한다(여기서 HTTP를 직접 다루지 않음).
        if settings is None:
            raise AppException(MobileErrorCode.MOBILE_SETTINGS_NOT_FOUND)
        return settings
