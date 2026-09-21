"""application · Helper — "이 허브에 지금 화이트리스트를 보낸다"의 절차를 소유한다.

허브 화이트리스트 설계(2판) §7 이 정본이다. 목록 계산 → 한도 → 메시지 조립 → 발행 순으로
간다. **배치·해제 유즈케이스와 수동 동기화가 이 절차 하나를 공유한다** — 그래서
`PlaceNodeOnHubUsecase`·`UnplaceNodeFromHubUsecase`·`SyncHubWhitelistUsecase` 셋 다
직접 `HubWhitelistPublisher.publish_hub_whitelist` 를 부르지 않고 이 서비스를 통해서만
부른다. 같은 절차를 세 곳에 흩으면 한도·목록 계산 규칙이 한쪽만 자란다.

**발행 실패와 검증 실패는 다르다(§3 D12) — 단, 최종 검수로 그 경계가 한 번 더 갈렸다.**

- 브로커 예외(연결 끊김 등)는 **항상 삼킨다** — `published=False` 로 돌려주고 배치는
  그대로 둔다. 발행이 안 됐다고 방금 만든 노드 행을 되돌리면, "DB 는 맞는데 허브는
  모른다"를 "아무것도 안 됐다"로 잘못 되돌리는 것이라 더 나쁘다 — 호출부(배치·해제·
  동기화 유즈케이스)는 커밋 **뒤에** 이 서비스를 부르므로 되돌릴 트랜잭션 자체가 이미
  없다.
- 메시지 조립 실패(`HubWhitelistService.build_publish` 가 던지는
  `AppException(HUB_NODE_LIMIT_EXCEEDED)`, 또는 pydantic `ValidationError`)는
  **원칙적으로 삼키지 않는다** — 이것은 "허브가 못 받았다"가 아니라 "서버가 계약을
  어기는 메시지를 만들려고 했다"는 프로그램 결함이라 브로커 장애와 같은 얼굴
  (`published=False`)로 숨기면 안 된다.
- NOTE **최종 검수 정정 — `after_commit=True` 일 때는 `HUB_NODE_LIMIT_EXCEEDED` 만
  예외적으로 삼킨다.** 배치·해제 유즈케이스는 **커밋 뒤에** 이 서비스를 부른다 — 커밋
  시점엔 한도 안이었지만 그 사이(다른 요청이 capacity 를 보고해 좁혔다거나) 한도가
  줄어 발행 단계에서 처음으로 초과가 드러날 수 있다. 이때 예외를 그대로 올리면 "노드
  행은 생겼는데 HTTP 는 409" 가 된다 — 되돌릴 것이 없는데 실패로 보이는 응답이라 더
  나쁘다. 그래서 `after_commit=True` 인 호출(배치·해제)에서 `HUB_NODE_LIMIT_EXCEEDED`
  는 `published=False` + 에러 로그(`hub_whitelist_publish_skipped`, 원인 포함)로
  접힌다 — `ValidationError` 등 **다른** 검증 실패는 여전히 진짜 프로그램 결함이라
  그대로 올라간다. `SyncHubWhitelistUsecase` 는 커밋이 없으므로(`after_commit=False`,
  기본값) 지금처럼 그대로 409 다 — 되돌릴 것이 없으니 숨길 이유도 없다.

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
from app.common.error import AppException, DeviceErrorCode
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

    async def publish(self, *, hub: Hub, after_commit: bool = False) -> HubWhitelistPublishResult:
        """`hub` 에 지금 계산한 목록을 발행한다.

        1. `list_member_macs` 로 그 허브 밑 멤버 전체(폐기 포함, 판정 없음)를 모은다.
        2. `HubWhitelistService.addresses_of` 로 폐기 제외·canonical 소문자·정렬한 목록을
           계산한다 — 폐기 제외 판정이 사는 유일한 자리다.
        3. `HubRepository.get_whitelist_report` 로 그 허브가 마지막으로 보고한 원문을 읽어
           `HubWhitelistReport.from_raw` 로 느슨하게 복원하고, `limit_for` 로 한도를 정한다.
        4. `build_publish` 로 메시지를 조립한다. **원칙적으로 여기서 나는 예외는 삼키지
           않는다** — `len(addresses) > limit` 이면 `AppException(HUB_NODE_LIMIT_EXCEEDED)`,
           잘못된 `now` 면 `ValueError` 다. **단, `after_commit=True` 이고 그 예외가
           정확히 `HUB_NODE_LIMIT_EXCEEDED` 면 예외로 안 올리고 `published=False` 로
           접는다**(최종 검수 정정 — 모듈 docstring NOTE 참조). `ValidationError` 등
           다른 검증 실패는 `after_commit` 과 무관하게 항상 그대로 올라간다.
        5. `HubWhitelistPublisher.publish_hub_whitelist` 로 내보낸다. **여기서 나는
           예외만 항상 삼킨다**(§3 D12) — `published=False` 로 접어 돌려준다.

        Args:
            hub: 발행 대상. `mac_address` 가 발행 토픽을, `id` 가 목록 계산의 경계를 정한다.
            after_commit: 호출부가 이미 커밋을 끝낸 뒤 부르는가. `True` 면 이 호출에서
                처음 드러난 `HUB_NODE_LIMIT_EXCEEDED` 를 예외로 올리지 않는다 — 되돌릴
                트랜잭션이 이미 없어 "행은 생겼는데 응답은 실패"가 되는 것을 막는다.
                배치(`PlaceNodeOnHubUsecase`)·해제(`UnplaceNodeFromHubUsecase`)가 `True`
                를 준다. 수동 동기화(`SyncHubWhitelistUsecase`)는 커밋이 없으므로 기본값
                `False` 를 그대로 쓴다 — 그 갈래는 지금처럼 409 가 맞다.

        Returns:
            그 호출의 `revision`·`request_id`(= 발행 시각의 Unix 초, 서로 같다)와 발행
            성공 여부.

        Raises:
            AppException(DeviceErrorCode.HUB_NODE_LIMIT_EXCEEDED): 계산한 목록이 한도를
                넘으면서 `after_commit=False` 일 때. 발행 시도 자체가 없다
                (`publisher.publish_hub_whitelist` 미호출).
            ValueError: 발행 시각의 Unix 초가 계약 범위 밖이면(시계 고장 — 프로그램 결함).
                `after_commit` 값과 무관하게 항상 올라간다.
        """
        members = self.node_repository.list_member_macs(hub.id)
        addresses = self.hub_whitelist_service.addresses_of(members)
        raw_report, _observed_at = self.hub_repository.get_whitelist_report(hub_id=hub.id)
        report = HubWhitelistReport.from_raw(raw_report)
        limit = self.hub_whitelist_service.limit_for(report)
        now = self.clock()
        try:
            message = self.hub_whitelist_service.build_publish(addresses, limit=limit, now=now)
        except AppException as exc:
            if not (after_commit and exc.error_code is DeviceErrorCode.HUB_NODE_LIMIT_EXCEEDED):
                raise
            # 커밋 뒤라 되돌릴 것이 없다 — 예외 대신 "발행 못 함"으로 접는다. `revision`
            # 은 `build_publish` 가 채 못 만든 값이라 여기서 같은 시각으로 대신 낸다
            # (그 함수가 계산했을 값과 같다 — 한도 검사가 revision 계산보다 먼저다).
            fallback_revision = int(now.timestamp())
            logger.error(
                "hub whitelist publish skipped after commit: hub_id=%s hub_mac=%s reason=%s",
                hub.id,
                hub.mac_address,
                exc.error_code.name,
                extra={
                    "_obs": {
                        "event": "hub_whitelist_publish_skipped",
                        "log_group": "system",
                        "payload": {
                            "hub_id": str(hub.id),
                            "hub_mac": hub.mac_address,
                            "reason": exc.error_code.name,
                        },
                    }
                },
            )
            return HubWhitelistPublishResult(
                revision=fallback_revision, request_id=fallback_revision, published=False
            )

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
