"""application · Usecase — 관리자가 지금 계산한 목록을 허브에 무조건 다시 보낸다.

허브 화이트리스트 설계(2판) §7·§9.3 이 정본이다. 트리거 셋(배치·되돌리기·수동 동기화)
중 마지막 자리 — 목록이 안 바뀌었어도 발행하고 싶을 때(예: 하트비트 유실 의심) 관리자가
누르는 손잡이다. 스위치·자동 재발행이 없는 이 판(§3 D5)에서는 이 버튼이 유일한 "다시
보내기" 경로다.
"""

from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.common.error import AppException, DeviceErrorCode
from app.core.application.device.hub.hub_audit import emit_hub_whitelist_sync_audit
from app.core.application.device.hub.whitelist_publish import (
    HubWhitelistPublishResult,
    HubWhitelistPublishService,
)
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.ports.repositories.hub_repository import HubRepository


class SyncHubWhitelistResult(BaseModel):
    """동기화 응답 — `POST /stores/{store_id}/hubs/{hub_id}/whitelist/sync`(설계 §9.3)."""

    model_config = ConfigDict(frozen=True)

    hub_id: UUID
    whitelist: HubWhitelistPublishResult


class SyncHubWhitelistUsecase:
    """지금 계산한 목록을 무조건 다시 발행한다. 배치·해제는 하지 않는다."""

    def __init__(
        self,
        hub_repository: HubRepository,
        whitelist_publish_service: HubWhitelistPublishService,
    ):
        self.hub_repository = hub_repository
        self.whitelist_publish_service = whitelist_publish_service

    async def execute(
        self, *, admin: DashboardSession, store_id: UUID, hub_id: UUID
    ) -> SyncHubWhitelistResult:
        """그 허브에 지금 목록을 무조건 다시 보낸다.

        1. 매장 경계.
        2. 무조건 발행 — 목록이 그대로여도 보낸다(§9.3).
        3. 감사 — 발행 실패(브로커 다운)여도 "눌렀다"는 남긴다.
        4. 현재 상태 Result.

        Args:
            admin: 동기화를 누른 관리자. `member_id` 가 감사에 실린다.
            store_id: 그 허브가 속해야 하는 매장 — 경계.
            hub_id: 대상 허브.

        Returns:
            발행 접수증. 목록이 한도를 넘으면 발행 자체가 실패로 올라간다(아래 Raises).

        Raises:
            AppException: 허브가 없거나 남의 매장 것이면 HUB_NOT_FOUND(404). 계산한
                목록이 한도를 넘으면 HUB_NODE_LIMIT_EXCEEDED(409, 발행 검증 실패 —
                `HubWhitelistPublishService.publish` 가 삼키지 않는다).
        """
        # 1 매장 경계.
        hub = self.hub_repository.find(store_id=store_id, hub_id=hub_id)
        if hub is None:
            raise AppException(DeviceErrorCode.HUB_NOT_FOUND)

        # 2 무조건 발행 — 목록이 그대로여도 보낸다(§9.3).
        whitelist = await self.whitelist_publish_service.publish(hub=hub)

        # 3 감사 — 발행 실패(브로커 다운)여도 "눌렀다"는 남긴다.
        emit_hub_whitelist_sync_audit(
            admin=admin,
            store_id=store_id,
            hub_id=hub.id,
            hub_mac=hub.mac_address,
            revision=whitelist.revision,
            published=whitelist.published,
        )

        # 4 현재 상태 Result.
        return SyncHubWhitelistResult(hub_id=hub.id, whitelist=whitelist)
