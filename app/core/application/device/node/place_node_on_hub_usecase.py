"""application · Usecase — 관리자가 대장의 노드 한 대를 허브 밑에 배치한다.

허브 화이트리스트 설계(2판) §7 이 정본이다. 배치는 곧 화이트리스트 변경이라 — 커밋 뒤
**항상** 발행이 뒤따른다(§3 D6). 같은 허브로의 재배치도 예외가 아니다 — 멱등이라 행은
안 바뀌어도, 재발행할 손잡이가 "같은 것 다시 배치" 말고 마땅치 않다는 것이 이 판의 결정이다.

- 밟는 순서: 1 매장 경계(그 허브가 그 매장 것인가) 2 한도(`HubWhitelistService.limit_for`,
  허브가 마지막으로 보고한 capacity) 3 원자 배치(`NodePlacementService.attach`) 4 발행
  (`HubWhitelistPublishService.publish`, 커밋 뒤 항상 — 이동이었으면 옛 허브에도) 5 감사
  6 Result.
- `NodePlacementService.attach` 는 그 자체로 원자(단일 Postgres 원자 호출)라 이 유즈케이스가
  따로 `UnitOfWork` 를 열지 않는다 — 형제 유즈케이스 `AssignHubUsecase` 와 같은 근거다
  (단일 저장소 호출 하나만 묶을 때는 UnitOfWork 가 아무 트랜잭션도 추가로 안 묶는다).
- **발행 실패(브로커 다운)는 이 유즈케이스를 실패시키지 않는다** — `HubWhitelistPublishService`
  가 이미 삼켜 `published=False` 로 돌려준다(§3 D12). 배치는 커밋됐으므로 응답은 200 이고
  `whitelist.published` 로 사람이 본다.
- NOTE **최종 검수 결정(C, 2026-09-21) — 같은 매장 안에서는 배치가 노드를 옮긴다.**
  대상 노드가 이미 같은 매장의 다른 허브에 있으면 409 대신 그 노드를 이 허브로
  옮긴다(행·이력·에어컨 페어링은 그대로, `hub_id` 만 바뀐다 — 판정은
  `NodePlacementService.attach` 가 진다). 옮긴 경우 **두 허브 모두에 발행한다** — 옛
  허브는 그 노드가 빠진 목록, 새 허브는 그 노드가 더해진 목록. 옛 허브 쪽은 한도
  판정이 없다(줄어들 뿐이다). 응답의 `moved_from_hub_id` 로 옮겼는지·어디서
  옮겼는지를 알린다(안 옮겼으면 `None`). 다른 매장의 다른 허브에 있으면 여전히 409
  `NODE_PLACED_ON_OTHER_HUB` 다.
"""

from datetime import datetime
from typing import Callable, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.common.clock import utc_now
from app.common.error import AppException, DeviceErrorCode
from app.core.application.device.hub.whitelist_publish import (
    HubWhitelistPublishResult,
    HubWhitelistPublishService,
)
from app.core.application.device.node.node_audit import emit_node_placement_audit
from app.core.application.device.result.node_detail_result import NodeDetailResult
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.domain.models.device.values.hub_whitelist_report import HubWhitelistReport
from app.core.domain.services.device.hub_whitelist_service import HubWhitelistService
from app.core.domain.services.device.node_placement_service import NodePlacementService
from app.core.ports.repositories.hub_repository import HubRepository


class PlaceNodeOnHubResult(BaseModel):
    """배치 응답 — `POST /stores/{store_id}/hubs/{hub_id}/nodes`(설계 §9.1).

    `moved_from_hub_id` 는 최종 검수 결정(C) — 같은 매장의 다른 허브에서 옮겨온
    경우에만 그 옛 허브를 싣는다. 새 배치·같은 허브 재배치(멱등)면 `None` 이다.
    """

    model_config = ConfigDict(frozen=True)

    node: NodeDetailResult
    whitelist: HubWhitelistPublishResult
    moved_from_hub_id: Optional[UUID] = None


class PlaceNodeOnHubUsecase:
    """대장의 노드 한 대를 허브 밑에 배치하고, 커밋 뒤 항상 발행한다."""

    def __init__(
        self,
        hub_repository: HubRepository,
        hub_whitelist_service: HubWhitelistService,
        node_placement_service: NodePlacementService,
        whitelist_publish_service: HubWhitelistPublishService,
        clock: Callable[[], datetime] = utc_now,
    ):
        self.hub_repository = hub_repository
        self.hub_whitelist_service = hub_whitelist_service
        self.node_placement_service = node_placement_service
        self.whitelist_publish_service = whitelist_publish_service
        self.clock = clock

    async def execute(
        self, *, admin: DashboardSession, store_id: UUID, hub_id: UUID, mac_address: str
    ) -> PlaceNodeOnHubResult:
        """대장의 `mac_address` 를 그 허브 밑에 배치한다.

        1. 매장 경계 — 그 허브가 그 매장 것인가.
        2. 한도 — 허브가 마지막으로 보고한 capacity 에서(없으면 하드 상한 12).
        3. 원자 배치 — 판정은 도메인(`NodePlacementService.attach`)이 진다. 같은 매장의
           다른 허브에 있었다면 여기서 옮겨진다(최종 검수 결정 C).
        4. 커밋 뒤 항상 발행(§3 D6) — 같은 허브 재배치(멱등)여도 예외 없다. 이동이었으면
           **옛 허브에도** 발행한다(그 노드가 빠진 목록을 알려야 한다).
        5. 감사 — 배치 뒤여야 "붙었다" 가 거짓이 되지 않는다. 이동이면 옛 허브도 싣는다.
        6. 화면 모양으로 옮긴다.

        Args:
            admin: 배치하는 관리자. `member_id` 가 감사에 실린다.
            store_id: 그 허브가 속해야 하는 매장 — 경계.
            hub_id: 배치 대상 허브.
            mac_address: 배치할 노드의 MAC(대장 표기 그대로, 채널이 정규화하지 않는다).

        Returns:
            배치된(이미 그 허브 밑이던, 또는 같은 매장의 다른 허브에서 옮겨온) 노드의
            화면 모양, 그 배치가 트리거한 발행의 접수증(대상 허브 것), 이동이었다면
            옛 허브 id.

        Raises:
            AppException: 허브가 없거나 남의 매장 것이면 HUB_NOT_FOUND(404). 그 밖은
                `NodePlacementService.attach` 가 던지는 것을 그대로 올린다 —
                DEVICE_NOT_REGISTERED(404) · DEVICE_RETIRED(409) · DEVICE_TYPE_MISMATCH
                (409) · **다른 매장**의 다른 허브에 있으면 NODE_PLACED_ON_OTHER_HUB(409)
                · HUB_NODE_LIMIT_EXCEEDED(409) · NODE_PLACEMENT_CONFLICT(409).
        """
        # 1 매장 경계 — 그 허브가 그 매장 것인가.
        hub = self.hub_repository.find(store_id=store_id, hub_id=hub_id)
        if hub is None:
            raise AppException(DeviceErrorCode.HUB_NOT_FOUND)

        # 2 한도 — 허브가 마지막으로 보고한 capacity 에서(없으면 하드 상한 12).
        raw_report, _observed_at = self.hub_repository.get_whitelist_report(hub_id=hub.id)
        limit = self.hub_whitelist_service.limit_for(HubWhitelistReport.from_raw(raw_report))

        # 3 원자 배치 — 판정은 도메인(`NodePlacementService.attach`)이 진다.
        now = self.clock()
        outcome = self.node_placement_service.attach(
            store_id=store_id, hub_id=hub.id, mac_address=mac_address, limit=limit, now=now
        )
        node = outcome.node

        # 4 커밋 뒤 항상 발행(§3 D6) — 같은 허브 재배치(멱등)여도 예외 없다.
        # `after_commit=True` — 배치는 이미 커밋됐다(위 3번). 이 발행 단계에서 처음
        # 드러난 HUB_NODE_LIMIT_EXCEEDED 를 예외로 올리면 "행은 생겼는데 응답은 실패"가
        # 된다(최종 검수 정정 — `HubWhitelistPublishService.publish` docstring 참조).
        whitelist = await self.whitelist_publish_service.publish(hub=hub, after_commit=True)

        # 최종 검수 결정(C) — 이동이었으면 옛 허브에도 발행한다(그 노드가 빠진 목록).
        # 한도 판정은 필요 없다 — 노드가 빠져 목록이 줄어들 뿐이다. 옛 허브도 같은
        # 매장이므로(도메인이 이미 그렇게 판정했다) 같은 store_id 로 다시 찾는다.
        if outcome.moved_from_hub_id is not None:
            old_hub = self.hub_repository.find(store_id=store_id, hub_id=outcome.moved_from_hub_id)
            if old_hub is not None:
                await self.whitelist_publish_service.publish(hub=old_hub, after_commit=True)

        # 5 감사 — 배치 뒤여야 "붙었다" 가 거짓이 되지 않는다. 이동이면 옛 허브도 싣는다.
        emit_node_placement_audit(
            event="node_placed_on_hub",
            message="노드를 허브에 배치",
            admin=admin,
            hub_id=hub.id,
            node_id=node.id,
            mac_address=node.mac_address,
            moved_from_hub_id=(
                str(outcome.moved_from_hub_id) if outcome.moved_from_hub_id is not None else None
            ),
        )

        # 6 화면 모양으로 옮긴다.
        return PlaceNodeOnHubResult(
            node=NodeDetailResult.of(node), whitelist=whitelist, moved_from_hub_id=outcome.moved_from_hub_id
        )
