import logging

from pydantic import ValidationError

from app.common.error import AppException, MobileErrorCode
from app.core.application.auth.current_session import CurrentSession
from app.core.domain.models import MobileTemperatureRange
from app.core.ports.repository import SensorRepository

logger = logging.getLogger(__name__)


class UpdateMobileTemperatureRangeUsecase:
    def __init__(self, repo: SensorRepository):
        self.repo = repo

    def execute(self, session: CurrentSession, request) -> MobileTemperatureRange:
        try:
            requested_range = MobileTemperatureRange(min_c=request.min_c, max_c=request.max_c)
        except ValidationError as exc:
            raise AppException(MobileErrorCode.INVALID_MOBILE_TEMPERATURE_RANGE) from exc

        updated_range = self.repo.update_mobile_temperature_range(
            store_id=session.store_id,
            min_c=requested_range.min_c,
            max_c=requested_range.max_c,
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
