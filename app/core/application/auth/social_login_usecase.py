from app.common.error import AppException, AuthErrorCode


class SocialLoginUsecase:
    def execute(self, request):
        raise AppException(AuthErrorCode.AUTH_NOT_IMPLEMENTED)
