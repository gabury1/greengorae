"""에어컨 등록 유스케이스."""

import logging
from datetime import datetime
from uuid import UUID
from decimal import Decimal
from typing import Callable, Optional
from app.common.clock import utc_now
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.domain.services.device.aircon_service import AirconService
from app.core.application.device.result import AirconResult

logger = logging.getLogger(__name__)


class CreateAirconUsecase:
    """에어컨 등록 유즈케이스.

    실행 흐름:
        1. store_id 존재 여부 검증 (AirconService 내부)
        2. 에어컨 레코드 생성 후 반환
    """

    def __init__(
        self,
        aircon_service: AirconService,
        clock: Callable[[], datetime] = utc_now,
    ):
        # 도메인 서비스를 주입받음(구체 리포지토리가 아니라 서비스 추상에 의존) → 조율만.
        # 시각은 usecase 가 읽어 도메인으로 내려보낸다(UpdateAirconUsecase 와 같은 자리).
        self._aircon_service = aircon_service
        self._clock = clock

    def execute(
        self,
        admin: DashboardSession,
        store_id: UUID,
        name: str,
        brand: str,
        protocol: str,
        rated_kw: Decimal,
        model: Optional[str] = None,
        install_location: Optional[str] = None,
    ) -> AirconResult:
        aircon = self._aircon_service.create(
            store_id,
            name,
            brand,
            protocol,
            rated_kw,
            model,
            install_location,
            now=self._clock(),
        )
        # 생성 성공 후에만 감사 로그 발행 — 실패 시 예외로 여기 도달 못하므로 "등록됨"의 진실성 보장.
        # _obs/log_group=audit 구조로 남겨 누가 어떤 장비를 등록했는지 추적 가능하게 한다.
        logger.info(
            "에어컨 등록",
            extra={
                "_obs": {
                    "event": "aircon_created",
                    "log_group": "audit",
                    "payload": {
                        # 행위자. 이게 없으면 "누가 등록했나" 를 프로덕션에서 못 답한다 —
                        # 아래 주석이 그걸 한다고 적어 놓고 실제로는 안 남기고 있었다.
                        "member_id": admin.member_id,
                        "store_id": str(aircon.store_id),
                        "aircon_id": str(aircon.id),
                        "brand": aircon.brand,
                        "protocol": aircon.protocol,
                    },
                }
            },
        )
        return AirconResult.of(aircon)
