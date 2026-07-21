import logging

# ══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case   [폴더: application/feedback]
# 왜 이 레이어인가: "모바일 손님 쾌적도 피드백 접수" 유스케이스 하나를 조율한다.
#   입력 type을 도메인 피드백 종류로 변환·검증하고, SensorRepository 포트로
#   저장을 위임한 뒤 감사 로그를 남긴다. DB·HTTP를 직접 만지지 않고(포트 경유),
#   자기만의 비즈니스 규칙 대신 driving측 입력과 도메인/포트를 잇는 조정만 한다.
# 의존 규칙: application → ports·domain 만 참조. adapters·fastapi·sqlalchemy 직접 import 금지.
# 경계 점검: ✅ import가 common.error(크로스커팅)·application.auth(같은 레이어)·
#   domain.models(안쪽)·ports.repository(계약)뿐. self.repo는 구체 클래스가 아닌
#   SensorRepository 포트 타입으로 주입받아 의존성 역전을 지킨다. 어댑터/인프라 참조 없음.
# ═══════════════════════════════════════════════════════
"""모바일 앱에서 올라온 손님 쾌적도 피드백(더워요/추워요/자동화 일시정지)을 접수하는 유스케이스.

핵심 책임:
- 외부 request.type 문자열을 도메인 feedback_type으로 매핑하고, 미지원 값이면 거부.
- 인증 세션(store_id·member_id)과 함께 피드백을 영속화 포트에 위임.
- 접수 사실을 audit 로그 그룹으로 남겨 이력 추적 가능하게 함.

주요 협력자: SensorRepository(포트, 저장), CurrentSession(인증 컨텍스트),
ComfortFeedback(도메인 모델, 반환), AppException/MobileErrorCode(크로스커팅 에러).
"""

from app.common.error import AppException, MobileErrorCode
from app.core.domain.models.session import CurrentSession
from app.core.domain.models import ComfortFeedback
from app.core.ports.repository import SensorRepository

logger = logging.getLogger(__name__)


# 외부 API의 완만한 요청 문자열 ↔ 도메인 내부 종류 코드의 안티커럽션 매핑.
# 여기 없는 type은 곧 미지원 → 유효성 실패로 이어진다.
FEEDBACK_TYPE_BY_REQUEST_TYPE = {
    "hot": "TOO_HOT",
    "cold": "TOO_COLD",
    "pause": "PAUSE_AUTOMATION",
}


class CreateMobileFeedbackUsecase:
    def __init__(self, repo: SensorRepository):
        self.repo = repo

    def execute(self, session: CurrentSession, request) -> ComfortFeedback:
        feedback_type = FEEDBACK_TYPE_BY_REQUEST_TYPE.get(request.type)
        # 매핑에 없는 type은 신뢰할 수 없는 외부 입력 → 저장 전에 400성 에러로 차단.
        if feedback_type is None:
            raise AppException(MobileErrorCode.INVALID_MOBILE_FEEDBACK_TYPE)
        feedback = self.repo.create_comfort_feedback(
            store_id=session.store_id,
            member_id=session.member_id,
            feedback_type=feedback_type,
        )
        # audit 로그 그룹으로 분류해 "누가 언제 어떤 피드백을 냈나" 이력을 남긴다.
        # UUID 등은 로그 직렬화 안전을 위해 str로 캐스팅.
        logger.info(
            "모바일 피드백 접수",
            extra={
                "_obs": {
                    "event": "mobile_feedback",
                    "log_group": "audit",
                    "payload": {
                        "member_id": str(session.member_id),
                        "store_id": str(session.store_id),
                        "feedback_type": feedback_type,
                    },
                }
            },
        )
        return feedback
