from app.common.error import AppException, AuthErrorCode


class GetCurrentSessionUsecase:
    def execute(self, authorization: str | None):
        raise AppException(AuthErrorCode.AUTH_NOT_IMPLEMENTED)
