from app.common.error import AppException, AuthErrorCode


class GetCurrentSessionUsecase:
    def execute(self):
        raise AppException(AuthErrorCode.AUTH_NOT_IMPLEMENTED)
