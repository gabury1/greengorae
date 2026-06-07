from app.common.error import AppException, MobileErrorCode


class UpdateMobileBusinessHoursUsecase:
    def execute(self, request):
        raise AppException(MobileErrorCode.MOBILE_NOT_IMPLEMENTED)
