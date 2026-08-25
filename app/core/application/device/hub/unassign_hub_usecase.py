"""application · Usecase — 허브 한 대를 매장에서 떼고 하위 노드를 놓아 준다.

대시보드 요청으로 허브 소속을 해제하고, 딸려 있던 노드의 에어컨 배정까지 함께 푼다.

- 밟는 순서: `HubService.unassign` 로 소속 해제·하위 노드 매핑 해제 → 그것이 돌려준
  MAC 과 노드 수로 감사.
- 규칙을 맡기는 도메인 서비스: `HubService.unassign`(매장 경계 판정·해제 판정·소속
  해제·하위 노드 매핑 해제를 한 트랜잭션으로). **경계 판정을 여기서 다시 치지 않는다** —
  같은 404 규칙을 두 모양으로 적으면 한쪽만 고쳐질 때 남의 매장 허브가 해제된다.
- 트랜잭션 경계: `HubService.unassign` 안이다 — 이 유즈케이스는 따로 열지 않는다.
- `clock` 은 도메인으로 내려가지만 `hubs.updated_at` 에는 닿지 않는다 — 그 컬럼은 DB
  시계를 유지한다(`app/common/clock.py` §6). `Hub.release_from_store` 가 요구하는 인자라
  여기서 읽지만, 저장 시점 값은 저장소가 `now()` 로 따로 찍는다(AssignHubUsecase 와
  같은 판정).
"""

from datetime import datetime
from typing import Callable
from uuid import UUID

from app.common.clock import utc_now
from app.core.application.device.hub.hub_audit import emit_hub_audit
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.domain.services.device.hub_service import HubService


class UnassignHubUsecase:
    """허브 한 대를 매장에서 떼고, 그 밑에 물려 있던 노드를 전부 놓아 준다."""

    def __init__(
        self,
        hub_service: HubService,
        clock: Callable[[], datetime] = utc_now,
    ):
        # 시각은 usecase 가 읽어 도메인으로 내려보낸다(선례: AssignHubUsecase).
        self.hub_service = hub_service
        self.clock = clock

    def execute(self, admin: DashboardSession, hub_id: UUID, store_id: UUID) -> int:
        """허브를 매장에서 떼고 하위 노드의 에어컨 배정을 함께 푼다.

        1. 소속 해제와 하위 노드 매핑 해제를 `HubService.unassign` 한 트랜잭션에 맡긴다.
           매장 경계도 그 안에서 판정된다 — 남의 매장 허브면 여기서 HUB_NOT_FOUND 로 끝난다.
        2. 그것이 돌려준 MAC 과 노드 수로 감사를 남긴다.

        Args:
            admin: 떼는 관리자. `member_id` 가 감사에 실린다.
            hub_id: 뗄 허브.
            store_id: 매장 경계. 남의 매장 허브 해제를 서비스가 막는다.

        Returns:
            함께 배정이 풀린 노드 수. 라우터가 그대로 응답 본문에 싣는다 — 해제가 남긴
            나머지 한 칸(MAC)은 감사로만 나간다.

        Raises:
            AppException(DeviceErrorCode.HUB_NOT_FOUND): 허브가 없거나 타 매장 소유일 때.
        """
        # 1. 소속 해제와 하위 노드 매핑 해제가 한 트랜잭션이다(도메인 서비스가 진다).
        #    유스케이스는 조율만 하고 규칙을 재구현하지 않는다.
        unassigned = self.hub_service.unassign(hub_id, store_id, now=self.clock())

        # 2. 감사. **딸려 해제된 노드 수**가 이 사건의 크기고, MAC 은 해제 뒤에 이 매장에서
        #    못 찾는 값이라 서비스가 읽어 둔 것을 그대로 받아 싣는다.
        emit_hub_audit(
            event="hub_unregistered",
            message="허브 해제",
            admin=admin,
            store_id=store_id,
            hub_id=hub_id,
            hub_mac=unassigned.hub_mac,
            unpaired_nodes=unassigned.unpaired_nodes,
        )
        return unassigned.unpaired_nodes
