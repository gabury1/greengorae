import logging
import math

from app.common.error import AppException, MobileErrorCode
from app.core.application.auth.current_session import CurrentSession
from app.core.domain.models import MobileTemperatureRange
from app.core.ports.repository import SensorRepository

logger = logging.getLogger(__name__)


MIN_SAFE_TARGET_TEMP_C = 16.0
MAX_SAFE_TARGET_TEMP_C = 30.0


class UpdateMobileTemperatureRangeUsecase:
    def __init__(self, repo: SensorRepository):
        self.repo = repo

    def execute(self, session: CurrentSession, request) -> MobileTemperatureRange:
        if not math.isfinite(request.min_c) or not math.isfinite(request.max_c):
            raise AppException(MobileErrorCode.INVALID_MOBILE_TEMPERATURE_RANGE)
        if request.min_c > request.max_c:
            raise AppException(MobileErrorCode.INVALID_MOBILE_TEMPERATURE_RANGE)
        if request.min_c < MIN_SAFE_TARGET_TEMP_C or request.max_c > MAX_SAFE_TARGET_TEMP_C:
            raise AppException(MobileErrorCode.INVALID_MOBILE_TEMPERATURE_RANGE)

        updated_range = self.repo.update_mobile_temperature_range(
            store_id=session.store_id,
            min_c=request.min_c,
            max_c=request.max_c,
        )
        if updated_range is None:
            raise AppException(MobileErrorCode.MOBILE_SETTINGS_NOT_FOUND)
        logger.info(
            "모바일 온도 범위 변경",
            extra={"_obs": {
                "event": "mobile_temp_range_updated",
                "log_group": "audit",
                "payload": {
                    "member_id": str(session.member_id),
                    "store_id": str(session.store_id),
                    "min_c": request.min_c,
                    "max_c": request.max_c,
                },
            }},
        )
        return updated_range
