"""domain · Service — "이 허브에 무엇을 보낼까"를 계산해서 보낸다."""

from __future__ import annotations

import logging
from datetime import datetime
from uuid import UUID

from pydantic import ValidationError

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device.hub import Hub
from app.core.domain.models.device.values.hub_whitelist_publication import HubWhitelistPublication
from app.core.domain.models.device.values.hub_whitelist_report import HubWhitelistReport
from app.core.domain.models.device.values.mac_address import MacAddress
from app.core.ports.contracts.hub_whitelist import (
    UINT32_MAX,
    WHITELIST_HARD_LIMIT,
    NodeMacView,
    WhitelistReplaceMessage,
)
from app.core.ports.external.message_broker import HubWhitelistPublisher
from app.core.ports.repositories.hub_repository import HubRepository
from app.core.ports.repositories.node_repository import NodeRepository

logger = logging.getLogger(__name__)

# 계약(mqtt-transport.md) — `restored` 는 재부팅 뒤 이전에 저장해 둔(NVS) 상태를 그대로
# 읽어 알린 것이지 새로 적용한 게 아니다("`restored` 는 옛 성공 응답을 다시 만들지
# 않는다"). 그 저장값은 예전에 `applied_saved` 로 확정됐던 것이므로 같은 확정 상태로 본다.
_SYNCED_PHASES = frozenset({"applied_saved", "restored"})


class HubWhitelistService:
    """허브에 보낼 화이트리스트를 계산하고, 그 발행 메시지를 조립해 내보낸다.

    시계는 안 쥔다 — `publish` 가 `now` 를 인자로 받는다. 시계 주입은 응용 계층
    한 곳에만 산다는 규약(`app/common/clock.py`)을 도메인 서비스도 따른다.
    """

    def __init__(
        self,
        node_repository: NodeRepository,
        hub_repository: HubRepository,
        publisher: HubWhitelistPublisher,
    ):
        self.node_repository = node_repository
        self.hub_repository = hub_repository
        self.publisher = publisher

    def addresses_of(self, members: tuple[NodeMacView, ...]) -> tuple[str, ...]:
        """이 허브에 보낼 주소 목록 — 폐기 안 된 것만 · canonical 소문자 · 정렬.

        **폐기 제외 판정이 사는 유일한 자리다.** 저장소(`NodeRepository.list_member_macs`)는
        폐기 여부를 안 거르고 원문 그대로(`NodeMacView.retired`) 돌려준다 — 판정이 SQL 과
        도메인 두 곳에 갈리는 것을 막는다.

        표기가 어긋난 값(대문자·소문자 혼용, 콜론 없음)이 섞여 들어와도 `MacAddress` 가
        canonical 로 접은 뒤 소문자로 다시 편다 — "소문자로 정규화한 뒤 정렬·중복검사·
        저장을 한다"는 계약을 못박아서다.
        """
        alive = (m for m in members if not m.retired)
        lowered = {MacAddress(value=m.mac_address).value.lower() for m in alive}
        return tuple(sorted(lowered))

    def limit_for(self, report: HubWhitelistReport | None) -> int:
        """capacity 규칙 — 이 한 곳에서만 판정한다.

        보고 자체가 없거나 `capacity` 를 안 실었으면 `WHITELIST_HARD_LIMIT`(기본 상한).
        값이 있으면 `min(WHITELIST_HARD_LIMIT, capacity)`. `capacity=0` 이면 한도도 0
        이라 빈 목록만 발행 가능하다 — `max(0, …)` 이 음수 capacity(있을 수 없지만
        원문을 강제로 검증하지 않으므로 방어) 를 0 으로 접는다.
        """
        if report is None or report.capacity is None:
            return WHITELIST_HARD_LIMIT
        return min(WHITELIST_HARD_LIMIT, max(0, report.capacity))

    def limit_of(self, hub_id: UUID) -> int:
        """그 허브의 지금 한도 — 마지막 보고를 읽어 `limit_for` 로 잰다.

        한도 조립이 사는 유일한 자리다 — 조회(`GetHubWhitelistUsecase`)·배치
        (`PlaceNodeOnHubUsecase`)·이 서비스의 `publish` 가 전부 이 메서드를 부른다.
        `HubRepository.get_whitelist_report` 가 준 원문을 `HubWhitelistReport.from_raw` 로
        느슨하게 복원한다 — 보고 자체가 없어도(`raw_report is None`) `from_raw(None)` 이
        capacity 없는 빈 보고를 내므로 `limit_for` 가 기본 상한으로 접는다. "보고가 아예
        없다"와 "capacity 를 안 실었다"를 한도 계산에서는 같은 값으로 다룬다 — `is_in_sync`
        처럼 "아예 없다"를 따로 갈라야 하는 판정은 이 메서드가 아니라 호출부가 진다.
        """
        raw_report, _observed_at = self.hub_repository.get_whitelist_report(hub_id=hub_id)
        return self.limit_for(HubWhitelistReport.from_raw(raw_report))

    def build_publish(
        self,
        addresses: tuple[str, ...],
        *,
        limit: int,
        now: datetime,
    ) -> WhitelistReplaceMessage:
        """발행 메시지를 조립한다. 개수가 한도를 넘으면 발행 자체를 거절한다.

        `revision`·`request_id` 는 저장하지 않고 **발행하는 순간의 Unix 초**를 그대로 쓴다
        — 그래서 둘은 항상 같은 값이다. **이 호출이 돌려주는 `published=true` 는 브로커에게
        전달했다는 뜻일 뿐, 허브가 받아 적용했다는 뜻이 아니다** — 허브가 교체 요청 하나를
        처리하는 동안(최대 약 10초) 도착한 다른 교체 요청은 허브가 Busy 로 거절하고, 그
        거절은 이 서비스에 안 보인다(브로커 전달까지만 본다). 실제 적용 여부는 호출부가
        `HubWhitelistService.is_in_sync` 로 따로 확인해야 한다.

        Raises:
            AppException(DeviceErrorCode.HUB_NODE_LIMIT_EXCEEDED): `len(addresses) > limit`.
            ValueError: `now` 의 Unix 초가 계약 범위(1..UINT32_MAX) 밖이면. 시계가
                1970-01-01 이전으로 고장 났거나(음수·0) 2106-02-07 을 넘겼을 때다 —
                둘 다 "허브가 거절할 값을 만들었다"는 프로그램 결함이지 사업 규칙
                거부가 아니라서 `AppException`(HTTP 코드가 있는 도메인 실패)이 아니라
                `ValueError` 로 못박는다(`MacAddress` 등 이 레포의 값 불변식과 같은 결).
                `WhitelistReplaceMessage` 자신도 같은 범위를 다시 재므로(그 타입
                docstring) 이 확인이 없어도 결국 막히지만, 여기서 먼저 재는 이유는
                실패 사유를 "revision 계산 자체가 틀렸다"로 명확히 남기기 위해서다.
        """
        if len(addresses) > limit:
            raise AppException(DeviceErrorCode.HUB_NODE_LIMIT_EXCEEDED)
        revision = int(now.timestamp())
        if not (1 <= revision <= UINT32_MAX):
            raise ValueError(f"발행 시각의 Unix 초가 계약 범위(1..{UINT32_MAX}) 밖이다: {revision} ({now!r})")
        return WhitelistReplaceMessage(request_id=revision, revision=revision, addresses=addresses)

    def is_in_sync(self, addresses: tuple[str, ...], report: HubWhitelistReport | None) -> bool:
        """계산한 목록이 허브가 마지막으로 적용했다고 보고한 것과 맞아떨어지는가.

        둘 다 참이어야 한다 — **주소가 같다** (`report.applied_addresses == addresses`) 그리고
        **phase 가 `applied_saved` 또는 `restored`** 다(`_SYNCED_PHASES`). 이 둘만 "확정된
        적용 상태"다 — `restored` 는 재부팅 뒤 저장해 둔 상태를 다시 읽은 것뿐이라 새 적용이
        아니지만, 그 저장값 자체가 예전에 `applied_saved` 로 확정됐던 것이라 같은 확정으로
        본다. 나머지 phase(`rejected`·`failed`·`recovery_required`·아직 처리 전인
        `unconfigured`·`received`·`accepted`, 계약의 phase 8종 중 이 둘을 뺀 나머지)는
        주소가 우연히 같아 보여도 허브가 그 상태를 확정하지 않은 것이므로 맞아떨어진다고
        말하지 않는다.

        보고 자체가 없으면(허브가 한 번도 알려오지 않음) 무조건 `False` 다 — "아직 모른다"를
        "맞다"로 접으면 실제로는 안 맞는 허브가 화면에서 맞는 것처럼 보인다.

        **비교할 때만 `addresses_of` 와 같은 정규화로 접는다** — `MacAddress` 로 접어
        소문자로 편다. `report.applied_addresses` 는 허브가 보낸 원문 그대로다
        (`HubWhitelistReport.from_raw` 가 강한 스키마로 재포장하지 않는다) — 실제
        허브(펌웨어 버그·옛 버전)가 콜론을 빼거나 대소문자를 안 지켜 보낼 수 있다.
        `addresses`(이 서비스가 계산한 `desired`)는 이미 `addresses_of` 가 이 정규화로
        접었으므로, 그 값과 그대로 비교하면 표기만 다른데 "안 맞다"로 잘못 판정한다.
        `MacAddress` 조차 못 접는 값(MAC 형식이 아예 아님)은 원문을 소문자로만 접어
        비교값을 만든다 — 비교 자체를 못 하게 만들기보다 "안 맞다"로 갈리게 둔다.
        `reported` 원문(GET 응답)은 이 정규화를 거치지 않는다 — 관측 그대로를 보여주는
        자리라서다.
        """
        if report is None:
            return False
        if report.applied_addresses is None:
            return False
        normalized_applied = tuple(sorted(self._fold_reported_mac(addr) for addr in report.applied_addresses))
        return report.phase in _SYNCED_PHASES and normalized_applied == addresses

    @staticmethod
    def _fold_reported_mac(raw: str) -> str:
        """허브 보고 원문 하나를 `desired` 목록과 같은 표기로 접는다.

        `MacAddress` 가 거부하면(콜론 유무와 무관하게 MAC 형식 자체가 아님) 원문을
        소문자로만 접는다 — `is_in_sync` 의 비교가 예외로 죽는 대신 "안 맞다"로 갈리게
        둔다.
        """
        try:
            return MacAddress(value=raw).value.lower()
        except ValidationError:
            return raw.lower()

    def skip_publish(
        self, *, hub_id: UUID, hub_mac: str | None, now: datetime, reason: str
    ) -> HubWhitelistPublication:
        """발행을 시도조차 못 했을 때 접는 자리 — 커밋 뒤 실패를 예외 대신 `published=False` 로 흡수한다.

        `publish` 의 `after_commit` 갈래(한도 초과)와 호출부가 발행 대상 허브 자체를 못
        찾은 갈래(예: 배치 이동의 옛 허브)가 같은 모양의 접힘이라 한 곳에 둔다.
        `revision`·`request_id` 는 발행을 시도했다면 났을 값과 같은 규칙(`now` 의 Unix
        초)으로 대신 낸다 — 실제로 조립되지 않았을 뿐 시각 자체는 이 호출 시점이 맞다.

        Args:
            hub_id: 발행하려던 허브.
            hub_mac: 발행 토픽이 됐을 MAC. 허브 자체를 못 찾아 모르면 `None`.
            now: 이 호출의 시각 — `revision`·`request_id` 가 이 값의 Unix 초다.
            reason: 로그에 남길 사유 짧은 코드(예: 에러코드 이름, `"OLD_HUB_NOT_FOUND"`).

        Returns:
            `published=False` 인 `HubWhitelistPublication`.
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
        self, *, hub: Hub, now: datetime, after_commit: bool = False
    ) -> HubWhitelistPublication:
        """`hub` 에 지금 계산한 목록을 발행한다.

        1. `list_member_macs` 로 그 허브 밑 멤버 전체(폐기 포함, 판정 없음)를 모은다.
        2. `addresses_of` 로 폐기 제외·canonical 소문자·정렬한 목록을 계산한다.
        3. `limit_of` 로 한도를 정한다.
        4. `build_publish` 로 메시지를 조립한다. 원칙적으로 여기서 나는 예외는 삼키지
           않는다 — `len(addresses) > limit` 이면 `AppException(HUB_NODE_LIMIT_EXCEEDED)`,
           잘못된 `now` 면 `ValueError` 다. `after_commit=True` 이고 그 예외가 정확히
           `HUB_NODE_LIMIT_EXCEEDED` 면 예외로 안 올리고 `published=False` 로 접는다.
           `ValidationError` 등 다른 검증 실패는 `after_commit` 과 무관하게 항상 그대로
           올라간다.
        5. `HubWhitelistPublisher.publish_hub_whitelist` 로 내보낸다. 여기서 나는 예외만
           항상 삼킨다 — `published=False` 로 접어 돌려준다.

        Args:
            hub: 발행 대상. `mac_address` 가 발행 토픽을, `id` 가 목록 계산의 경계를 정한다.
            now: 발행 시각. 호출부(응용 계층)의 시계에서 받는다 — `revision`·`request_id`
                가 이 값의 Unix 초다.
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
        addresses = self.addresses_of(members)
        limit = self.limit_of(hub.id)
        try:
            message = self.build_publish(addresses, limit=limit, now=now)
        except AppException as exc:
            if not (after_commit and exc.error_code is DeviceErrorCode.HUB_NODE_LIMIT_EXCEEDED):
                raise
            # 커밋 뒤라 되돌릴 것이 없다 — 예외 대신 "발행 못 함"으로 접는다. `revision`
            # 은 `build_publish` 가 채 못 만든 값이라 `skip_publish` 가 같은 시각으로
            # 대신 낸다(그 함수가 계산했을 값과 같다 — 한도 검사가 revision 계산보다 먼저다).
            return self.skip_publish(
                hub_id=hub.id, hub_mac=hub.mac_address, now=now, reason=exc.error_code.name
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

        return HubWhitelistPublication(
            revision=message.revision, request_id=message.request_id, published=published
        )
