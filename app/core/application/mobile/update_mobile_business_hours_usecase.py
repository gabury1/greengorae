from app.common.error import AppException, MobileErrorCode
from app.core.application.auth.current_session import CurrentSession


class UpdateMobileBusinessHoursUsecase:
    def execute(self, session: CurrentSession, request):
        raise AppException(MobileErrorCode.MOBILE_NOT_IMPLEMENTED)
