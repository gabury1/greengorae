from app.common.error import AppException, MobileErrorCode
from app.core.application.auth.current_session import CurrentSession


class GetMobileHomeUsecase:
    def execute(self, session: CurrentSession):
        raise AppException(MobileErrorCode.MOBILE_NOT_IMPLEMENTED)
