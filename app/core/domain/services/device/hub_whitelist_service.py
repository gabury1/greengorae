"""domain · Service — "이 허브에 무엇을 보낼까"를 계산해서 화이트리스트 명령으로 기록한다."""

from __future__ import annotations

import logging
from datetime import datetime
from uuid import UUID

from pydantic import ValidationError

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device.device_command import DeviceCommand
from app.core.domain.models.device.enums.command_source import CommandSource
from app.core.domain.models.device.enums.command_type import CommandType
from app.core.domain.models.device.hub import Hub
from app.core.domain.models.device.values.hub_whitelist_publication import HubWhitelistPublication
from app.core.domain.models.device.values.hub_whitelist_report import HubWhitelistReport
from app.core.domain.models.device.values.mac_address import MacAddress
from app.core.ports.contracts.hub_whitelist import (
    UINT32_MAX,
    WHITELIST_HARD_LIMIT,
    NodeMacView,
    HubWhitelistCommand,
)
from app.core.domain.services.device.command_dispatch_service import CommandDispatchService
from app.core.domain.services.device.command_number_service import CommandNumberService
from app.core.ports.repositories.hub_repository import HubRepository
from app.core.ports.repositories.node_repository import NodeRepository

logger = logging.getLogger(__name__)

# `restored` 는 재부팅 뒤 NVS 에서 읽은 목록 — 예전에 `applied_saved` 로 확정된 값이다.
_SYNCED_PHASES = frozenset({"applied_saved", "restored"})


class HubWhitelistService:
    """허브에 보낼 화이트리스트를 계산하고 명령으로 기록한다. 시계는 안 쥔다 — `now` 를 받는다.

    보내는 일은 제어 워커가 한다. 이 서비스는 `SET_WHITELIST` 행을 세워 `dispatch` 에 넘기는 데까지다.
    """

    def __init__(
        self,
        node_repository: NodeRepository,
        hub_repository: HubRepository,
        *,
        command_number_service: CommandNumberService,
        command_dispatch_service: CommandDispatchService,
    ):
        self.node_repository = node_repository
        self.hub_repository = hub_repository
        self.command_number_service = command_number_service
        self.command_dispatch_service = command_dispatch_service

    def addresses_of(self, members: tuple[NodeMacView, ...]) -> tuple[str, ...]:
        """보낼 주소 목록 — 폐기 제외 · 소문자 · 정렬. 폐기 판정은 여기에만 있다(저장소는 안 거른다)."""
        alive = (m for m in members if not m.retired)
        lowered = {MacAddress(value=m.mac_address).value.lower() for m in alive}
        return tuple(sorted(lowered))

    def limit_for(self, report: HubWhitelistReport | None) -> int:
        """capacity 규칙 — 보고나 capacity 가 없으면 12, 있으면 min(12, capacity). 음수는 0."""
        if report is None or report.capacity is None:
            return WHITELIST_HARD_LIMIT
        return min(WHITELIST_HARD_LIMIT, max(0, report.capacity))

    def limit_of(self, hub_id: UUID) -> int:
        """그 허브의 지금 한도 — 마지막 보고를 읽어 `limit_for` 로 잰다."""
        raw_report, _observed_at = self.hub_repository.get_whitelist_report(hub_id=hub_id)
        return self.limit_for(HubWhitelistReport.from_raw(raw_report))

    def build_command(
        self,
        addresses: tuple[str, ...],
        *,
        limit: int,
        revision: int,
    ) -> HubWhitelistCommand:
        """발행 메시지를 조립한다. revision = request_id — 허브별 단조 증가, 시각 이상이다.

        한도 검사가 먼저다 — 한도 초과면 `revision` 은 이미 발급된 번호라도 이 메시지엔
        안 실린다(호출자가 번호를 쓸지 버릴지는 `publish` 의 몫).

        Raises:
            AppException: 한도 초과면 HUB_NODE_LIMIT_EXCEEDED.
            ValueError: `revision` 이 1..UINT32_MAX 밖이면(프로그램 결함 — 정상 채번은
                `HubRepository.next_whitelist_revision` 이 CHECK 로 이미 막는다).
        """
        if len(addresses) > limit:
            raise AppException(DeviceErrorCode.HUB_NODE_LIMIT_EXCEEDED)
        if not (1 <= revision <= UINT32_MAX):
            raise ValueError(f"revision 이 계약 범위(1..{UINT32_MAX}) 밖이다: {revision}")
        return HubWhitelistCommand(request_id=revision, revision=revision, addresses=addresses)

    def is_in_sync(self, addresses: tuple[str, ...], report: HubWhitelistReport | None) -> bool:
        """허브가 이 목록을 확정했나 — 주소가 같고 phase 가 `applied_saved`·`restored` 일 때만.

        보고가 없으면 False("모른다"를 "맞다"로 접지 않는다). 허브 보고는 원문이라
        `addresses_of` 와 같은 정규화로 접어서 비교한다.
        """
        if report is None:
            return False
        if report.applied_addresses is None:
            return False
        normalized_applied = tuple(sorted(self._fold_reported_mac(addr) for addr in report.applied_addresses))
        return report.phase in _SYNCED_PHASES and normalized_applied == addresses

    @staticmethod
    def _fold_reported_mac(raw: str) -> str:
        """보고 원문 MAC 하나를 소문자 canonical 로. MAC 이 아니면 소문자만 — 비교가 "안 맞다"로 갈린다."""
        try:
            return MacAddress(value=raw).value.lower()
        except ValidationError:
            return raw.lower()

    def skip_publish(
        self, *, hub_id: UUID, hub_mac: str | None, now: datetime, reason: str
    ) -> HubWhitelistPublication:
        """발행을 못 했을 때 `published=False` 로 접고 로그를 남긴다.

        커밋 뒤 한도 초과(`publish`)와 옛 허브를 못 찾은 이동(배치)이 쓴다.
        `hub_mac` 은 허브를 못 찾았으면 None, `reason` 은 로그용 짧은 코드.
        """
        fallback_revision = int(now.timestamp())
        logger.error(
            "hub whitelist publish skipped: hub_id=%s hub_mac=%s reason=%s",
            hub_id,
            hub_mac,
            reason,
            extra={
                "_obs": {
                    "event": "hub_whitelist_publish_skipped",
                    "log_group": "system",
                    "payload": {
                        "hub_id": str(hub_id),
                        "hub_mac": hub_mac,
                        "reason": reason,
                    },
                }
            },
        )
        return HubWhitelistPublication(
            revision=fallback_revision, request_id=fallback_revision, published=False
        )

    async def publish(
        self, *, hub: Hub, now: datetime, actor_member_id: str, after_commit: bool = False
    ) -> HubWhitelistPublication:
        """`hub` 에 지금 계산한 목록을 `SET_WHITELIST` 명령으로 기록하고 제어 워커에게 넘긴다.

        1. 멤버를 모아 `addresses_of` 로 목록을 계산한다.
        2. `limit_of` 로 한도를 정한다.
        3. **한도를 먼저 잰다.** 초과면 채번을 아예 안 부른다 — 쓰지도 못할 번호를
           태우지 않는다. `after_commit` 이면 `published=False` 로 접고, 아니면 그대로
           올린다.
        4. 한도 안이면 `HubRepository.next_whitelist_revision` 으로 revision 을 받아
           `build_command` 로 계약 범위를 확인한다.
        5. 그 허브의 명령 번호를 받아 행을 세우고 `dispatch` 한다. 큐에 못 넣어도 행은 남고
           와치독이 다시 넣으므로 늘 「접수됨」(`published=True`)이다.

        Args:
            actor_member_id: 화이트리스트를 바꾼 관리자. 행의 `member_id` 로 남는다.
            after_commit: 배치·해제처럼 이미 커밋한 뒤면 True — 되돌릴 게 없어 409 대신 접는다.
                동기화는 False(한도 초과면 409).

        Raises:
            AppException: `after_commit=False` 이고 한도 초과면 HUB_NODE_LIMIT_EXCEEDED.
            ValueError: 채번·조립의 계약 범위 위반(프로그램 결함).
        """
        # 1
        members = self.node_repository.list_member_macs(hub.id)
        addresses = self.addresses_of(members)
        # 2
        limit = self.limit_of(hub.id)

        # 3
        if len(addresses) > limit:
            if not after_commit:
                raise AppException(DeviceErrorCode.HUB_NODE_LIMIT_EXCEEDED)
            # 커밋 뒤라 되돌릴 것이 없다 — "발행 못 함"으로 접는다. 번호는 안 쓴다.
            return self.skip_publish(
                hub_id=hub.id,
                hub_mac=hub.mac_address,
                now=now,
                reason=DeviceErrorCode.HUB_NODE_LIMIT_EXCEEDED.name,
            )

        # 4
        revision = self.hub_repository.next_whitelist_revision(hub_id=hub.id, floor=int(now.timestamp()))
        message = self.build_command(addresses, limit=limit, revision=revision)

        # 5
        command = DeviceCommand.issue(
            command_type=CommandType.SET_WHITELIST,
            payload={"revision": message.revision, "addresses": list(message.addresses)},
            source=CommandSource.MANUAL,
            now=now,
            hub_id=hub.id,
            store_id=hub.store_id,
            member_id=UUID(actor_member_id),
            cmd_id=self.command_number_service.next(hub_mac=hub.mac_address),
        )
        await self.command_dispatch_service.dispatch(command)

        return HubWhitelistPublication(
            revision=message.revision, request_id=message.request_id, published=True
        )
