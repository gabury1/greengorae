"""허브 등록 해제 유스케이스 (매장에서 허브를 분리)."""

from datetime import datetime
from typing import Callable
from uuid import UUID

from app.common.clock import utc_now
from app.common.error import AppException, DeviceErrorCode
from app.core.application.device.hub.hub_audit import emit_hub_audit
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.domain.services.device.hub_service import HubService


class UnregisterHubUsecase:
    """허브 한 대를 매장에서 떼고, 그 밑에 물려 있던 노드를 전부 놓아 준다."""

    def __init__(
        self,
        hub_service: HubService,
        clock: Callable[[], datetime] = utc_now,
    ):
        # 도메인 서비스를 주입받는다(구체 인프라가 아님) → 의존성 역전 유지
        # 시각은 usecase 가 읽어 도메인으로 내려보낸다(선례: RegisterHubUsecase).
        # 도메인 서비스·엔티티는 시계를 모르고 `now` 를 받기만 한다.
        #
        # NOTE 이 값은 `hubs.updated_at` 에 **닿지 않는다** — `Hub.release_from_store` 가
        # 요구하는 인자라 여기서 읽지만, 저장소 U 슬롯은 그 컬럼에 `now()`(DB 시계)를
        # 찍는다(하트비트와 같은 시계여야 한다는 clock 규약 §6 판정). RegisterHubUsecase
        # 의 같은 주석과 한 문장이다.
        self._hub_service = hub_service
        self.clock = clock

    def execute(self, admin: DashboardSession, hub_id: UUID, store_id: UUID) -> int:
        """허브를 매장에서 떼고 하위 노드의 에어컨 배정을 함께 푼다.

        1. 지우기 전에 허브를 읽는다 — 감사에 실을 MAC 은 해제 뒤에 못 찾는다.
        2. 소속 해제와 하위 노드 매핑 해제를 `HubService.unregister` 한 트랜잭션에 맡긴다.
        3. 딸려 해제된 노드 수까지 감사로 남긴다.

        Args:
            admin: 떼는 관리자. `member_id` 가 감사에 실린다.
            hub_id: 뗄 허브.
            store_id: 매장 경계. 남의 매장 허브 해제를 1단계에서 막는다.

        Returns:
            함께 배정이 풀린 노드 수. 라우터가 그대로 응답 본문에 싣는다.

        Raises:
            AppException(DeviceErrorCode.HUB_NOT_FOUND): 허브가 없거나 타 매장 소유일 때.
        """
        # 1. 지우기 전에 읽는다 — 감사에 실을 MAC 은 해제 뒤에는 이 매장에서 못 찾는다.
        #    없거나 남의 매장 것이면 서비스도 같은 코드로 거절하므로 판정이 갈리지 않는다.
        hub = self._hub_service.get_by_id(hub_id)
        if hub is None or not hub.belongs_to_store(store_id):
            raise AppException(DeviceErrorCode.HUB_NOT_FOUND)

        # 2. 소속 해제와 하위 노드 매핑 해제가 한 트랜잭션이다(도메인 서비스가 진다).
        #    유스케이스는 조율만 하고 규칙을 재구현하지 않는다.
        unpaired = self._hub_service.unregister(hub_id, store_id, now=self.clock())

        # 3. 감사. **딸려 해제된 노드 수**가 이 사건의 크기다.
        emit_hub_audit(
            event="hub_unregistered",
            message="허브 해제",
            admin=admin,
            store_id=store_id,
            hub_id=hub_id,
            hub_mac=hub.mac_address,
            unpaired_nodes=unpaired,
        )
        return unpaired
