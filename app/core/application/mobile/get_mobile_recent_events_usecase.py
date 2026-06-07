from app.common.error import AppException, MobileErrorCode
from app.core.application.auth.current_session import CurrentSession


class GetMobileRecentEventsUsecase:
    def execute(self, session: CurrentSession, limit: int, cursor: str | None):
        raise AppException(MobileErrorCode.MOBILE_NOT_IMPLEMENTED)
