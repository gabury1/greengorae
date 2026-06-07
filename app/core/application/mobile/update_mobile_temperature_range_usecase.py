from app.common.error import AppException, MobileErrorCode


class UpdateMobileTemperatureRangeUsecase:
    def execute(self, request):
        raise AppException(MobileErrorCode.MOBILE_NOT_IMPLEMENTED)
