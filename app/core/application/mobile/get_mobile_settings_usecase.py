from app.common.error import AppException, MobileErrorCode


class GetMobileSettingsUsecase:
    def execute(self):
        raise AppException(MobileErrorCode.MOBILE_NOT_IMPLEMENTED)
