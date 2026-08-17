"""application · Usecase — 아직 매장에 없는 허브 한 대를 매장에 할당한다.

대시보드가 지정한 허브를 매장에 붙이고, 누가 붙였는지를 감사로 남긴다.

- 존재·미할당 판정과 배정을 `HubService.assign` 한 번으로 맡긴다 — 원자적으로 진다.
- 규칙을 짓지 않는다. 할당 판정·배정은 `HubService` 가 쥔다.
- 트랜잭션을 열지 않는다. 판정·배정을 `HubService.assign` 한 호출에 맡긴다.
- `clock` 은 도메인으로 내려가지만 `hubs.updated_at` 에는 닿지 않는다 — 그 컬럼은 DB
  시계를 유지한다(`app/common/clock.py` §6). `Hub.assign_to_store` 가 요구하는 인자라
  여기서 읽지만, 저장 시점 값은 저장소가 `now()` 로 따로 찍는다
  (`ports/repositories/hub_repository.py` 의 `announce`·`update` docstring).
"""

from datetime import datetime
from typing import Callable
from uuid import UUID

from app.common.clock import utc_now
from app.core.application.device.hub.hub_audit import emit_hub_audit
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.domain.services.device.hub_service import HubService
from app.core.application.device.result.hub_detail_result import HubDetailResult


class AssignHubUsecase:
    """아직 매장에 없는 허브 한 대를 매장에 할당하고, 누가 붙였는지를 남긴다."""

    def __init__(
        self,
        hub_service: HubService,
        clock: Callable[[], datetime] = utc_now,
    ):
        # 시각은 usecase 가 읽어 도메인으로 내려보낸다(선례: CreateAirconUsecase).
        self.hub_service = hub_service
        self.clock = clock

    def execute(
        self, admin: DashboardSession, mac_address: str, store_id: UUID, name: str
    ) -> HubDetailResult:
        """미할당 허브를 매장에 할당한다.

        1. 존재·미할당 판정과 배정을 `HubService.assign` 한 번으로 맡긴다 —
           유스케이스는 규칙을 재현하지 않고 도메인이 원자적으로 결정·반영하게 둔다.
        2. 누가 붙였는지 감사로 남긴다.
        3. 화면 계약으로 옮겨 낸다.

        Args:
            admin: 할당하는 관리자. `member_id` 가 감사에 실린다.
            mac_address: 붙일 허브의 자연키.
            store_id: 배정할 매장.
            name: 매장 안에서 부를 이름.

        Returns:
            매장에 할당된 허브의 화면 모양.

        Raises:
            AppException: 그 MAC 의 미할당 허브가 없으면 HUB_NOT_UNREGISTERED,
                이미 다른 매장에 붙어 있으면 HUB_ALREADY_REGISTERED.
        """
        # 1 판정과 배정이 한 도메인 호출이다 — 트랜잭션 경계와 규칙이 한 곳에 모인다.
        hub = self.hub_service.assign(mac_address, store_id, name, now=self.clock())

        # 2 감사. 할당 뒤여야 "붙었다" 가 거짓이 되지 않는다.
        emit_hub_audit(
            event="hub_registered",
            message="허브 등록",
            admin=admin,
            store_id=store_id,
            hub_id=hub.id,
            hub_mac=hub.mac_address,
        )

        # 3 화면 모양으로 옮긴다.
        return HubDetailResult.of(hub)
