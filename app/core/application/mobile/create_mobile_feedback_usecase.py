from app.common.error import AppException, MobileErrorCode


class CreateMobileFeedbackUsecase:
    def execute(self, request):
        raise AppException(MobileErrorCode.MOBILE_NOT_IMPLEMENTED)
