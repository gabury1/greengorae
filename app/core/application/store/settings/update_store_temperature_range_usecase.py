"""application · Usecase — 사장님이 보낸 목표 온도범위를 매장 정책에 반영한다.

값객체의 거절을 이 채널의 에러 코드로 옮기는 것이 이 파일의 몫이다.

- 밟는 순서: `TemperatureRange` 로 검증 → `ControlPolicyRepository.retune` 갱신 →
  부재 승격 → 감사 로그 → Result 조립
- 규칙을 맡기는 자리: `TemperatureRange` 값객체(유한·역전 금지·16~30℃)
- 트랜잭션 경계: 저장소의 단문 UPDATE 안이다 — 따로 열지 않는다
- 부작용: `control_policies` 의 대표 정책을 쓴다. 다음 제어 판단부터 듣는다
"""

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

    def execute(self, *, session: MobileSession, min_c: float, max_c: float) -> TemperatureRangeUpdateResult:
        """온도범위를 검증해 매장 정책에 반영하고, 반영된 값을 돌려준다.

        1. `TemperatureRange` 값객체로 검증한다 — 값 규칙의 정본이 거기다.
        2. `ControlPolicyRepository.retune` 으로 대표 정책을 갱신한다.
           **되돌릴 수 없는 지점이다.**
        3. 대상이 없으면 도메인 에러로 승격한다.
        4. 감사 로그를 남긴다.
        5. `TemperatureRangeResult` 로 옮겨 담는다.

        Args:
            session: 어느 매장 설정인지를 정한다.
            min_c: 섭씨 하한. 유한값이어야 하고 16~30℃ 안이어야 한다.
            max_c: 섭씨 상한. 같은 조건이고 하한보다 커야 한다.
        Returns:
            반영된 온도범위와 반영 시점 안내 문구.
        Raises:
            AppException: 값 규칙 위반이면 `MobileErrorCode.INVALID_MOBILE_TEMPERATURE_RANGE`.
                대상 정책이 없으면 `MobileErrorCode.MOBILE_SETTINGS_NOT_FOUND`.
        """
        # 1 값 규칙은 값객체가 진다 — 여기서는 그 거절을 이 채널의 코드로 옮기기만 한다.
        try:
            requested_range = TemperatureRange(min_c=min_c, max_c=max_c)
        except ValidationError as exc:
            raise AppException(MobileErrorCode.INVALID_MOBILE_TEMPERATURE_RANGE) from exc

        # 2 대표 정책을 갱신한다. **되돌릴 수 없는 지점이다.** 세션의 `store_id` 가 `str`
        #   이라 여기서 한 번 접는다(사용자 입력이 아니라 DB uuid 를 문자열로 만든 값이라
        #   새 실패 경로가 아니다).
        updated_range = self.control_policy_repository.retune(
            store_id=UUID(session.store_id),
            min_temp=requested_range.min_c,
            max_temp=requested_range.max_c,
            now=self.clock(),
        )
        # 3 갱신 대상이 없었다는 뜻이라 부재로 승격한다(대표 정책이 없는 매장).
        if updated_range is None:
            raise AppException(MobileErrorCode.MOBILE_SETTINGS_NOT_FOUND)

        # 4 되돌릴 수 없는 변경이라 누가 무엇으로 바꿨는지 audit 그룹에 남긴다.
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
        # 5 반영된 값을 되비춘다 — 값객체를 그대로 흘리지 않는다.
        return TemperatureRangeUpdateResult(
            temperature_range=TemperatureRangeResult.of(updated_range),
        )
