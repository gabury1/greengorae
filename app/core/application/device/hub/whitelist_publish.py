"""application · Helper — "이 허브에 지금 화이트리스트를 보낸다"의 절차를 소유한다.

허브 화이트리스트 설계(2판) §7 이 정본이다. 목록 계산 → 한도 → 메시지 조립 → 발행 순으로
간다. **배치·해제 유즈케이스와 수동 동기화가 이 절차 하나를 공유한다** — 그래서
`PlaceNodeOnHubUsecase`·`UnplaceNodeFromHubUsecase`·`SyncHubWhitelistUsecase` 셋 다
직접 `HubWhitelistPublisher.publish_hub_whitelist` 를 부르지 않고 이 서비스를 통해서만
부른다. 같은 절차를 세 곳에 흩으면 한도·목록 계산 규칙이 한쪽만 자란다.

**발행 실패와 검증 실패는 다르다(§3 D12).**

- 브로커 예외(연결 끊김 등)는 **삼킨다** — `published=False` 로 돌려주고 배치는 그대로
  둔다. 발행이 안 됐다고 방금 만든 노드 행을 되돌리면, "DB 는 맞는데 허브는 모른다"를
  "아무것도 안 됐다"로 잘못 되돌리는 것이라 더 나쁘다 — 호출부(배치·해제·동기화 유즈케이스)
  는 커밋 **뒤에** 이 서비스를 부르므로 되돌릴 트랜잭션 자체가 이미 없다.
- 메시지 조립 실패(`HubWhitelistService.build_publish` 가 던지는
  `AppException(HUB_NODE_LIMIT_EXCEEDED)`, 또는 pydantic `ValidationError`)는 **삼키지
  않는다** — 이것은 "허브가 못 받았다"가 아니라 "서버가 계약을 어기는 메시지를 만들려고
  했다"는 프로그램 결함이라 브로커 장애와 같은 얼굴(`published=False`)로 숨기면 안 된다.

주요 협력자: `NodeRepository.list_member_macs`(목록 재료, 폐기 포함 원문) ·
`HubRepository.get_whitelist_report`(capacity 재료, 허브가 마지막으로 보고한 원문) ·
`HubWhitelistService`(목록·한도·메시지 계산의 유일한 정본) · `HubWhitelistPublisher`
(발행 포트 — MQTT 어댑터 `MqttPublisher` 가 구현) · `clock`(발행 시각 = `revision`·
`request_id`).
"""

import logging
from datetime import datetime
from typing import Callable

from pydantic import BaseModel, ConfigDict

from app.common.clock import utc_now
from app.core.domain.models.device.hub import Hub
from app.core.domain.models.device.values.hub_whitelist_report import HubWhitelistReport
from app.core.domain.services.device.hub_whitelist_service import HubWhitelistService
from app.core.ports.external.message_broker import HubWhitelistPublisher
from app.core.ports.repositories.hub_repository import HubRepository
from app.core.ports.repositories.node_repository import NodeRepository

logger = logging.getLogger(__name__)


class HubWhitelistPublishResult(BaseModel):
    """발행 한 번의 접수증 — 라우터 응답의 `whitelist` 자리에 그대로 실린다.

    `revision`·`request_id` 는 저장되지 않은 값이다(§3 D2) — 그 호출 순간의 Unix 초를
    그대로 옮길 뿐이라 재발행하면 값이 바뀐다.
    """

    model_config = ConfigDict(frozen=True)

    revision: int
    request_id: int
    published: bool


class HubWhitelistPublishService:
    """ "지금 이 허브가 받아야 할 목록"을 계산해 발행한다."""

    def __init__(
        self,
        node_repository: NodeRepository,
        hub_repository: HubRepository,
        hub_whitelist_service: HubWhitelistService,
        publisher: HubWhitelistPublisher,
        clock: Callable[[], datetime] = utc_now,
    ):
        self.node_repository = node_repository
        self.hub_repository = hub_repository
        self.hub_whitelist_service = hub_whitelist_service
        self.publisher = publisher
        self.clock = clock

    async def publish(self, *, hub: Hub) -> HubWhitelistPublishResult:
        """`hub` 에 지금 계산한 목록을 발행한다.

        1. `list_member_macs` 로 그 허브 밑 멤버 전체(폐기 포함, 판정 없음)를 모은다.
        2. `HubWhitelistService.addresses_of` 로 폐기 제외·canonical 소문자·정렬한 목록을
           계산한다 — 폐기 제외 판정이 사는 유일한 자리다.
        3. `HubRepository.get_whitelist_report` 로 그 허브가 마지막으로 보고한 원문을 읽어
           `HubWhitelistReport.from_raw` 로 느슨하게 복원하고, `limit_for` 로 한도를 정한다.
        4. `build_publish` 로 메시지를 조립한다. **여기서 나는 예외는 삼키지 않는다** —
           `len(addresses) > limit` 이면 `AppException(HUB_NODE_LIMIT_EXCEEDED)`, 잘못된
           `now` 면 `ValueError` 다.
        5. `HubWhitelistPublisher.publish_hub_whitelist` 로 내보낸다. **여기서 나는
           예외만 삼킨다**(§3 D12) — `published=False` 로 접어 돌려준다.

        Args:
            hub: 발행 대상. `mac_address` 가 발행 토픽을, `id` 가 목록 계산의 경계를 정한다.

        Returns:
            그 호출의 `revision`·`request_id`(= 발행 시각의 Unix 초, 서로 같다)와 발행
            성공 여부.

        Raises:
            AppException(DeviceErrorCode.HUB_NODE_LIMIT_EXCEEDED): 계산한 목록이 한도를
                넘으면. 발행 시도 자체가 없다(`publisher.publish_hub_whitelist` 미호출).
            ValueError: 발행 시각의 Unix 초가 계약 범위 밖이면(시계 고장 — 프로그램 결함).
        """
        members = self.node_repository.list_member_macs(hub.id)
        addresses = self.hub_whitelist_service.addresses_of(members)
        raw_report, _observed_at = self.hub_repository.get_whitelist_report(hub_id=hub.id)
        report = HubWhitelistReport.from_raw(raw_report)
        limit = self.hub_whitelist_service.limit_for(report)
        now = self.clock()
        # 검증 실패(HUB_NODE_LIMIT_EXCEEDED · ValidationError)는 여기서 안 잡는다 — 그대로
        # 위로 던진다. 브로커 예외와 같은 try 에 넣으면 "허브가 못 받았다"와 "서버가 계약을
        # 어기는 메시지를 만들려 했다"가 똑같이 `published=False` 얼굴을 하게 된다.
        message = self.hub_whitelist_service.build_publish(addresses, limit=limit, now=now)

        published = True
        try:
            await self.publisher.publish_hub_whitelist(hub_mac=hub.mac_address, message=message)
        except Exception:
            published = False
            logger.exception(
                "hub whitelist publish failed: hub_id=%s hub_mac=%s revision=%s",
                hub.id,
                hub.mac_address,
                message.revision,
            )

        return HubWhitelistPublishResult(
            revision=message.revision, request_id=message.request_id, published=published
        )
