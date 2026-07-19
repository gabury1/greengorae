#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case (패키지 공개 API 취합기)   [폴더: application/auth]
# 왜 이 레이어인가: auth 유스케이스들(소셜로그인·토큰갱신·로그아웃·세션조회·개발용 토큰 발급)과
#   세션 값객체 CurrentSession을 한데 모아 재노출(re-export)하는 패키지 진입점이다.
#   자체 로직은 없고 오직 application/auth 하위 유스케이스 모듈만 끌어와 __all__로 공개한다.
#   조율 대상이 전부 이 레이어 안의 유스케이스이므로 이 파일도 Application에 속한다.
# 의존 규칙: application → ports·domain 방향만. adapters(HTTP/DB/MQTT)나 fastapi·sqlalchemy 직접 import 금지.
# 경계 점검: ✅ 여섯 import 전부 app.core.application.auth.* (같은 application 레이어 내부)만 참조 —
#   어댑터·프레임워크·인프라 import 0. 취합기로서 경계 위반 없음.
#═══════════════════════════════════════════════════════
"""auth 애플리케이션 패키지의 공개 API 취합기.

목적: 인증 관련 유스케이스와 세션 값객체를 패키지 최상위에서 한 번에 import 할 수 있게
      재노출한다(`from app.core.application.auth import SocialLoginUsecase` 형태).
핵심책임: 하위 모듈의 심볼을 모아 __all__로 명시적 공개 목록을 고정 — 무엇이 이 패키지의
          공식 API인지 경계를 긋는다.
주요 협력자: CurrentSession(세션 값객체) 및 다섯 유스케이스
             (Dev/GetCurrentSession/Logout/RefreshToken/SocialLogin). 모두 동일 application 레이어.
"""

from app.core.application.auth.current_session import CurrentSession
from app.core.application.auth.dev_auth_token_usecase import DevAuthTokenUsecase
from app.core.application.auth.get_current_session_usecase import GetCurrentSessionUsecase
from app.core.application.auth.logout_usecase import LogoutUsecase
from app.core.application.auth.refresh_token_usecase import RefreshTokenUsecase
from app.core.application.auth.social_login_usecase import SocialLoginUsecase

# __all__: 와일드카드 import 시 노출 심볼을 못박아 패키지의 공식 API 경계를 명시한다.
__all__ = [
    "CurrentSession",
    "DevAuthTokenUsecase",
    "GetCurrentSessionUsecase",
    "LogoutUsecase",
    "RefreshTokenUsecase",
    "SocialLoginUsecase",
]
