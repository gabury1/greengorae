from app.common.error import AppException, MobileErrorCode
from app.core.application.auth.current_session import CurrentSession
from app.core.ports.repository import SensorRepository


class GetMobileSettingsUsecase:
    def __init__(self, repo: SensorRepository):
        self.repo = repo

    def execute(self, session: CurrentSession):
        settings = self.repo.get_mobile_settings(session.store_id)
        if settings is None:
            raise AppException(MobileErrorCode.MOBILE_SETTINGS_NOT_FOUND)
        return settings
