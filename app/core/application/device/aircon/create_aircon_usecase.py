"""application · Usecase — 관리자가 매장에 에어컨 한 대를 등록한다.

대시보드가 보낸 값으로 에어컨을 만들어 저장하고, 누가 등록했는지를 감사로 남긴다. 시각을
읽어 도메인에 내려보내고, 결과를 화면 계약(`AirconDetailResult`)으로 옮긴다. 값 규칙은
지지 않는다 — 길이·범위는 채널 DTO 가, 식별자·초기 상태는 엔티티가 진다.

- 밟는 순서: 매장 실재 확인·엔티티 생성·저장 → 등록 감사 → 화면 계약으로 조립.
- 규칙을 맡기는 협력자: `AirconService`(매장 실재 확인 · 엔티티 팩토리 · 저장).
- 트랜잭션을 열지 않는다 — 저장은 `AirconService.create` 호출 하나로 끝난다.
"""

import logging
from datetime import datetime
from decimal import Decimal
from typing import Callable, Optional
from uuid import UUID

from app.common.clock import utc_now
from app.core.application.device.result.aircon_detail_result import AirconDetailResult
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.domain.services.device.aircon_service import AirconService

logger = logging.getLogger(__name__)


class CreateAirconUsecase:
    """에어컨 등록 유즈케이스.

    NOTE **값 규칙이 느슨한 것은 의도다.** 오늘의 생성 경로는 관대한 팩토리
    (`Aircon.register_as_submitted`)를 타서 목록 밖 `protocol`·공백 이름·앞뒤 공백이
    그대로 저장된다. 엄격한 짝(`Aircon.register`)이 있지만 켤지는 별건으로 미뤄져 있다
    — 프로덕션에 목록 밖 값이 실재해 켜면 그 행을 다시 등록할 수 없다(백로그 F-15).
    """

    def __init__(
        self,
        aircon_service: AirconService,
        clock: Callable[[], datetime] = utc_now,
    ):
        self.aircon_service = aircon_service
        self.clock = clock

    def execute(
        self,
        *,
        admin: DashboardSession,
        store_id: UUID,
        name: str,
        brand: str,
        protocol: str,
        rated_kw: Decimal,
        model: Optional[str] = None,
        install_location: Optional[str] = None,
    ) -> AirconDetailResult:
        """에어컨 한 대를 등록한다.

        1. 매장 실재를 확인하고 엔티티를 만들어 `AirconService` 로 저장한다.
        2. 누가 등록했는지 감사로 남긴다 — 저장 뒤여야 거짓이 안 된다.
        3. 화면 계약(`AirconDetailResult`)으로 옮겨 낸다.

        Args:
            admin: 등록하는 관리자. `member_id` 가 감사에 실린다.
            store_id: 소속 매장. 실재 여부는 `AirconService` 가 확인한다.
            name, brand, protocol, rated_kw: 필수 값. 길이·범위는 채널 DTO 가 이미 걸렀다.
            model, install_location: 선택 값. 미입력이면 None 그대로 저장된다.

        Returns:
            등록된 에어컨의 화면 모양. 이것이 응답 본문 자체다.

        Raises:
            AppException: 매장이 없으면 STORE_NOT_FOUND,
                같은 매장에 같은 이름이 있으면 DASHBOARD_AIRCON_NAME_TAKEN
                (저장소가 유니크 위반을 번역한다).
        """

        # 1 매장 실재 확인 · 엔티티 생성 · 저장. 셋이 한 자리인 것은 저장소가
        #   유니크 위반을 409 로 번역해야 해서다 — 가르면 그 번역이 갈 곳이 없다.
        aircon = self.aircon_service.create(
            store_id,
            name,
            brand,
            protocol,
            rated_kw,
            model,
            install_location,
            now=self.clock(),
        )

        # 2 감사. **저장 뒤여야 한다** — 실패하면 예외로 여기 못 오므로 "등록됐다" 가
        #   거짓이 되지 않는다.
        logger.info(
            "에어컨 등록",
            extra={
                "_obs": {
                    "event": "aircon_created",
                    "log_group": "audit",
                    "payload": {
                        "member_id": admin.member_id,  # 행위자 — 없으면 "누가" 를 못 답한다
                        "store_id": str(aircon.store_id),
                        "aircon_id": str(aircon.id),
                        "brand": aircon.brand,
                        "protocol": aircon.protocol,  # 목록 밖 값일 수 있다(F-15)
                    },
                }
            },
        )

        # 3 화면 모양으로 옮긴다 — 엔티티를 그대로 내보내지 않는다.
        return AirconDetailResult.of(aircon)
