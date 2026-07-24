import logging

"""모바일 앱에서 올라온 손님 쾌적도 피드백(더워요/추워요/자동화 일시정지)을 접수하는 유스케이스.

핵심 책임:
- 외부 request.type 문자열을 도메인 feedback_type으로 매핑하고, 미지원 값이면 거부.
- 인증 세션(store_id·member_id)과 함께 피드백을 영속화 포트에 위임.
- 접수 사실을 audit 로그 그룹으로 남겨 이력 추적 가능하게 함.

주요 협력자: FeedbackRepository(포트, 저장), CurrentSession(인증 컨텍스트),
ComfortFeedback(도메인 모델, 반환), AppException/MobileErrorCode(크로스커팅 에러).
"""

from app.common.error import AppException, MobileErrorCode
from app.core.domain.models.auth.values.session import CurrentSession
from app.core.domain.models import ComfortFeedback
from app.core.ports.repositories.feedback_repository import FeedbackRepository

logger = logging.getLogger(__name__)


# 외부 API의 완만한 요청 문자열 ↔ 도메인 내부 종류 코드의 안티커럽션 매핑.
# 여기 없는 type은 곧 미지원 → 유효성 실패로 이어진다.
FEEDBACK_TYPE_BY_REQUEST_TYPE = {
    "hot": "TOO_HOT",
    "cold": "TOO_COLD",
    "pause": "PAUSE_AUTOMATION",
}


class CreateMobileFeedbackUsecase:
    def __init__(self, feedback_repository: FeedbackRepository):
        self.feedback_repository = feedback_repository

    def execute(self, session: CurrentSession, request) -> ComfortFeedback:
        feedback_type = FEEDBACK_TYPE_BY_REQUEST_TYPE.get(request.type)
        # 매핑에 없는 type은 신뢰할 수 없는 외부 입력 → 저장 전에 400성 에러로 차단.
        if feedback_type is None:
            raise AppException(MobileErrorCode.INVALID_MOBILE_FEEDBACK_TYPE)
        feedback = self.feedback_repository.create_comfort_feedback(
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
