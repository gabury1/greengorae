"""모바일 목표 온도범위 변경 유스케이스 — 요청값을 검증해 매장 설정에 반영한다."""

import logging
from datetime import datetime
from typing import Callable
from uuid import UUID

from pydantic import BaseModel, ValidationError

from app.common.clock import utc_now
from app.common.error import AppException, MobileErrorCode
from app.core.application.store.settings.result.temperature_range_result import (
    TemperatureRangeResult,
)
from app.core.domain.models.auth.values.session import MobileSession
from app.core.domain.models import TemperatureRange
from app.core.ports.repositories.control_policy_repository import ControlPolicyRepository

logger = logging.getLogger(__name__)


class TemperatureRangeUpdateResult(BaseModel):
    """application · Result — 온도범위 저장 결과.

    `UpdateStoreTemperatureRangeUsecase` 의 반환이며 그대로 응답 본문이 된다. 저장된 값을
    되비추고, 이 변경이 언제 실제로 듣는지를 한 문장으로 함께 싣는다.
    """

    temperature_range: TemperatureRangeResult
    message: str = "다음 자동제어 판단부터 반영됩니다"
    # 즉시 반영이 아니라 다음 제어 tick 부터 적용됨을 사용자에게 명시(오해 방지).


class UpdateStoreTemperatureRangeUsecase:
    def __init__(
        self,
        control_policy_repository: ControlPolicyRepository,
        clock: Callable[[], datetime] = utc_now,
    ):
        # 온도범위는 `stores` 가 아니라 `control_policies`(매장 대표 정책)에 산다.
        # 전에는 그 UPDATE 가 StoreRepository 에 얹혀 있었다 — 포트 분리 근거는
        # `ports/repositories/control_policy_repository.py` 모듈 docstring.
        self.control_policy_repository = control_policy_repository
        # clock 규약 §2 — `control_policies.updated_at` 에 찍히는 앱 시계.
        self.clock = clock

    def execute(self, session: MobileSession, min_c: float, max_c: float) -> TemperatureRangeUpdateResult:
        """온도범위를 검증해 매장에 저장하고, 대상 없으면 도메인 에러로 승격한다."""
        try:
            requested_range = TemperatureRange(min_c=min_c, max_c=max_c)
        except ValidationError as exc:
            raise AppException(MobileErrorCode.INVALID_MOBILE_TEMPERATURE_RANGE) from exc

        updated_range = self.control_policy_repository.retune(
            # 세션의 `store_id` 는 `str` 이다(`MobileSession` 의 TODO 참조). 포트는 UUID 로
            # 통일했으므로 여기서 한 번 변환한다. **새 실패 경로가 아니다** — 이 값은
            # 사용자 입력이 아니라 `build_current_session` 이 `str(context.store.id)` 로
            # 만든 것이고, 그 원본은 DB 의 uuid 컬럼이다.
            store_id=UUID(session.store_id),
            min_temp=requested_range.min_c,
            max_temp=requested_range.max_c,
            now=self.clock(),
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
        return TemperatureRangeUpdateResult(
            temperature_range=TemperatureRangeResult.of(updated_range),
        )
