"""application · Usecase — 지금 계산한 목록과 허브가 마지막으로 보고한 원문을 나란히 보여준다.

허브 화이트리스트 설계(2판) §7·§9.4 가 정본이다. **발행이 없다** — 이 유즈케이스는 조회
전용이다. 1판의 `sync_state` 5단계는 없다(§3 D5) — 서버가 "맞다/안 맞다"를 판정해 이름표를
붙이지 않고, 계산된 목록(`desired`)과 허브 원문(`reported`)을 그대로 나란히 낸다. 사람이
`desired.addresses` 와 `reported.applied_addresses`(그리고 `phase`)를 눈으로 맞춰 본다.

**`in_sync` 는 예외다** — 코디네이터가 3단계 착수 시 추가로 확정한 항목이라 설계 문서
§9.4 예시 JSON에는 없다(H3 에서 문서를 따라잡는다). 판정은 `HubWhitelistService.is_in_sync`
하나만 쓴다 — 이 유즈케이스는 그 판정을 재현하지 않는다.
"""

from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device.values.hub_whitelist_report import HubWhitelistReport
from app.core.domain.services.device.hub_whitelist_service import HubWhitelistService
from app.core.ports.repositories.hub_repository import HubRepository
from app.core.ports.repositories.node_repository import NodeRepository


class HubWhitelistDesired(BaseModel):
    """지금 계산한 목록 — `desired` 자리(설계 §9.4)."""

    model_config = ConfigDict(frozen=True)

    addresses: tuple[str, ...]
    count: int
    limit: int


class GetHubWhitelistResult(BaseModel):
    """조회 응답 — `GET /stores/{store_id}/hubs/{hub_id}/whitelist`(설계 §9.4)."""

    model_config = ConfigDict(frozen=True)

    hub_id: UUID
    desired: HubWhitelistDesired
    # 허브가 한 번도 보고하지 않았으면 `None`. 원문(`hubs.whitelist_report`)에
    # `observed_at`(← `whitelist_reported_at`)을 얹은 것을 **그대로** 옮긴다 — 강한
    # 스키마로 재포장하지 않는다(§3 D3, 원문 보존이 관측 칸의 존재 이유다).
    reported: dict | None = None
    in_sync: bool


class GetHubWhitelistUsecase:
    """조회 전용 — 발행하지 않는다."""

    def __init__(
        self,
        hub_repository: HubRepository,
        node_repository: NodeRepository,
        hub_whitelist_service: HubWhitelistService,
    ):
        self.hub_repository = hub_repository
        self.node_repository = node_repository
        self.hub_whitelist_service = hub_whitelist_service

    def execute(self, *, store_id: UUID, hub_id: UUID) -> GetHubWhitelistResult:
        """그 허브의 지금 상태를 조회한다. **발행 0회.**

        1. 매장 경계.
        2. `list_member_macs` + `HubWhitelistService.addresses_of` 로 `desired` 계산.
        3. `hubs.whitelist_report`/`whitelist_reported_at` 원문을 `reported` 로 그대로 얹는다.
        4. `HubWhitelistService.is_in_sync` 하나로 `in_sync` 를 잰다 — 재현하지 않는다.
        5. Result.

        Args:
            store_id: 그 허브가 속해야 하는 매장 — 경계.
            hub_id: 조회 대상 허브.

        Returns:
            계산한 목록(`desired`), 허브가 마지막으로 보고한 원문(`reported`, 없으면
            `None`), 그리고 `HubWhitelistService.is_in_sync` 하나로 잰 `in_sync`.

        Raises:
            AppException(DeviceErrorCode.HUB_NOT_FOUND): 허브가 없거나 남의 매장 것이면.
        """
        hub = self.hub_repository.find(store_id=store_id, hub_id=hub_id)
        if hub is None:
            raise AppException(DeviceErrorCode.HUB_NOT_FOUND)

        members = self.node_repository.list_member_macs(hub.id)
        addresses = self.hub_whitelist_service.addresses_of(members)

        raw_report, observed_at = self.hub_repository.get_whitelist_report(hub_id=hub.id)
        # `is_in_sync` 의 "보고 자체가 없다" 갈래는 `report is None` 으로 구분한다 — 허브가
        # 한 번도 보고하지 않았으면 `from_raw` 로 접지 않고 그대로 `None` 을 넘긴다.
        report = HubWhitelistReport.from_raw(raw_report) if raw_report is not None else None
        limit = self.hub_whitelist_service.limit_for(report)

        reported = None
        if raw_report is not None:
            # 원문 + observed_at 을 그대로 옮긴다(설계 §9.4) — 필드를 골라 재포장하지 않는다.
            reported = {**raw_report, "observed_at": observed_at}

        in_sync = self.hub_whitelist_service.is_in_sync(addresses, report)

        return GetHubWhitelistResult(
            hub_id=hub.id,
            desired=HubWhitelistDesired(addresses=addresses, count=len(addresses), limit=limit),
            reported=reported,
            in_sync=in_sync,
        )
