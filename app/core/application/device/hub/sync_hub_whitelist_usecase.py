"""application · Usecase — 관리자가 지금 계산한 목록을 허브에 무조건 다시 보낸다."""

from datetime import datetime
from typing import Callable
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.common.clock import utc_now
from app.common.error import AppException, DeviceErrorCode
from app.core.application.device.hub.hub_audit import emit_hub_audit
from app.core.domain.models.device.values.hub_whitelist_publication import HubWhitelistPublication
from app.core.domain.services.device.hub_whitelist_service import HubWhitelistService
from app.core.ports.repositories.hub_repository import HubRepository


class SyncHubWhitelistResult(BaseModel):
    """동기화 응답 — `POST /stores/{store_id}/hubs/{hub_id}/whitelist/sync`."""

    model_config = ConfigDict(frozen=True)

    hub_id: UUID  # 동기화 대상 허브.
    # 이 발행의 접수증. `published=False` 는 브로커 발행 실패 하나뿐이다 — 한도
    # 초과(409)는 `publish` 가 예외로 올려 이 Result 자체가 안 만들어진다.
    whitelist: HubWhitelistPublication


class SyncHubWhitelistUsecase:
    """지금 계산한 목록을 무조건 다시 발행한다. 배치·해제는 하지 않는다."""

    def __init__(
        self,
        hub_repository: HubRepository,
        hub_whitelist_service: HubWhitelistService,
        clock: Callable[[], datetime] = utc_now,
    ):
        self.hub_repository = hub_repository
        self.hub_whitelist_service = hub_whitelist_service
        self.clock = clock

    async def execute(self, *, actor_member_id: str, store_id: UUID, hub_id: UUID) -> SyncHubWhitelistResult:
        """그 허브에 지금 목록을 무조건 다시 보낸다.

        1. 매장 경계.
        2. 무조건 발행 — 목록이 그대로여도 보낸다.
        3. 감사 — 발행이 브로커 실패로 published=false 여도 "눌렀다"는 남긴다.
        4. 현재 상태 Result.

        Args:
            actor_member_id: 동기화를 누른 사람. 감사에 실린다. 세션 자체가 아니라
                식별자만 받는다 — 라우터가 세션에서 풀어 넘긴다.
            store_id: 그 허브가 속해야 하는 매장 — 경계.
            hub_id: 대상 허브.

        Returns:
            발행 접수증. 목록이 한도를 넘으면 발행 자체가 실패로 올라간다(아래 Raises).

        Raises:
            AppException: 허브가 없거나 남의 매장 것이면 HUB_NOT_FOUND(404). 계산한
                목록이 한도를 넘으면 HUB_NODE_LIMIT_EXCEEDED(409, 발행 검증 실패 —
                `HubWhitelistService.publish` 가 삼키지 않는다). 이 경우 감사는 안
                남는다 — 3번(감사)에 도달하기 전에 예외로 빠진다.
        """
        # 1 매장 경계.
        hub = self.hub_repository.find(store_id=store_id, hub_id=hub_id)
        if hub is None:
            raise AppException(DeviceErrorCode.HUB_NOT_FOUND)

        # 2 무조건 기록 — 목록이 그대로여도 보낸다.
        whitelist = await self.hub_whitelist_service.publish(
            hub=hub, now=self.clock(), actor_member_id=actor_member_id
        )

        # 3 감사 — 「접수됨」이면 남긴다. 한도
        #   초과(409)는 위 publish 가 예외로 올려 여기 도달하지 않으므로 감사가 안 남는다.
        emit_hub_audit(
            event="hub_whitelist_sync_requested",
            message="허브 화이트리스트 수동 동기화",
            actor_member_id=actor_member_id,
            store_id=store_id,
            hub_id=hub.id,
            hub_mac=hub.mac_address,
            revision=whitelist.revision,
            published=whitelist.published,
        )

        # 4 현재 상태 Result.
        return SyncHubWhitelistResult(hub_id=hub.id, whitelist=whitelist)
