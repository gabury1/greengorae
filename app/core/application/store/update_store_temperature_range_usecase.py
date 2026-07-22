"""모바일 목표 온도범위 변경 유스케이스 — 요청값을 검증해 매장 설정에 반영한다."""

import logging

from pydantic import ValidationError

from app.common.error import AppException, MobileErrorCode
from app.core.domain.models.session import CurrentSession
from app.core.domain.models import MobileTemperatureRange
from app.core.ports.repositories.store_repository import StoreRepository

logger = logging.getLogger(__name__)


class UpdateStoreTemperatureRangeUsecase:
    def __init__(self, store_repository: StoreRepository):
        self.store_repository = store_repository

    def execute(self, session: CurrentSession, min_c: float, max_c: float) -> MobileTemperatureRange:
        """온도범위를 검증해 매장에 저장하고, 대상 없으면 도메인 에러로 승격한다."""
        try:
            requested_range = MobileTemperatureRange(min_c=min_c, max_c=max_c)
        except ValidationError as exc:
            raise AppException(MobileErrorCode.INVALID_MOBILE_TEMPERATURE_RANGE) from exc

        updated_range = self.store_repository.update_store_temperature_range(
            store_id=session.store_id,
            min_c=requested_range.min_c,
            max_c=requested_range.max_c,
        )
        if updated_range is None:
            raise AppException(MobileErrorCode.MOBILE_SETTINGS_NOT_FOUND)
        logger.info(
            "모바일 온도 범위 변경",
            extra={
                "_obs": {
                    "event": "mobile_temp_range_updated",
                    "log_group": "audit",
                    "payload": {
                        "member_id": str(session.member_id),
                        "store_id": str(session.store_id),
                        "min_c": min_c,
                        "max_c": max_c,
                    },
                }
            },
        )
        return updated_range
