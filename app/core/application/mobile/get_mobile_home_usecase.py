from app.common.error import AppException, MobileErrorCode


class GetMobileHomeUsecase:
    def execute(self):
        raise AppException(MobileErrorCode.MOBILE_NOT_IMPLEMENTED)
