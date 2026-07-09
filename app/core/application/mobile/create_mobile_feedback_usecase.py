import logging

from app.common.error import AppException, MobileErrorCode
from app.core.application.auth.current_session import CurrentSession
from app.core.domain.models import ComfortFeedback
from app.core.ports.repository import SensorRepository

logger = logging.getLogger(__name__)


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
        if feedback_type is None:
            raise AppException(MobileErrorCode.INVALID_MOBILE_FEEDBACK_TYPE)
        feedback = self.repo.create_comfort_feedback(
            store_id=session.store_id,
            member_id=session.member_id,
            feedback_type=feedback_type,
        )
        logger.info(
            "모바일 피드백 접수",
            extra={"_obs": {
                "event": "mobile_feedback",
                "log_group": "audit",
                "payload": {
                    "member_id": str(session.member_id),
                    "store_id": str(session.store_id),
                    "feedback_type": feedback_type,
                },
            }},
        )
        return feedback
