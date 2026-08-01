"""모바일 설정 조회 유스케이스.

목적: 인증 세션의 store_id에 해당하는 모바일 설정을 반환한다.
핵심 책임: 조회 위임 + 부재 시 실패 신호(도메인 에러) 변환. 규칙 판정은 하지 않는다.
주요 협력자:
  - StoreQueries (조회 포트): get_settings 로 실제 저장소 조회를 위임.
  - MobileSession (application): 어느 매장 컨텍스트인지(store_id) 제공.
  - AppException / MobileErrorCode (common): 설정 부재를 상위로 전달할 에러 표현.

정본이 아니라 조회 포트를 쓴다 — stores ⨝ control_policies 투영이라 엔티티 하나로
답할 수 없고, 범위 밖 legacy 온도를 보존하는 관용도 읽기 전용이어야 한다.
"""

from app.common.error import AppException, MobileErrorCode
from app.core.domain.models.auth.values.session import MobileSession
from app.core.ports.queries.store_queries import StoreQueries


# TODO : 현재는 매장 하나를 가정하고 짜여진 코드
class GetStoreSettingsUsecase:
    def __init__(self, store_queries: StoreQueries):
        # 구체 저장소가 아닌 포트 타입으로 주입받아 인프라 교체에 열려 있음.
        self.store_queries = store_queries

    def execute(self, session: MobileSession):
        """세션의 store_id로 매장 설정을 조회하고, 없으면 도메인 에러로 승격한다."""
        settings = self.store_queries.get_settings(session.store_id)
        # None = 해당 매장 설정 미존재. 유스케이스 경계에서 도메인 에러로 승격해
        # 어댑터가 알아서 상태코드로 번역하게 한다(여기서 HTTP를 직접 다루지 않음).
        if settings is None:
            raise AppException(MobileErrorCode.MOBILE_SETTINGS_NOT_FOUND)
        return settings
