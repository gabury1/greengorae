from app.common.error import AppException, MobileErrorCode


class GetMobileRecentEventsUsecase:
    def execute(self, limit: int, cursor: str | None):
        raise AppException(MobileErrorCode.MOBILE_NOT_IMPLEMENTED)
