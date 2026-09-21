"""domain · Service — "이 허브에 무엇을 보낼까"를 소유한다.

허브 화이트리스트 설계(2판) §5.3 이 정본이다. 순수 함수 셋 + 판정 하나 — 저장소를 안 쥔다.
1판의 동명 서비스는 `HubWhitelistRepository` 를 주입받았지만, 그 포트 자체가 걷혔다(목록을
저장하지 않고 매번 계산하기로 했으므로, §3 D1) — 그래서 이 서비스는 값만 받고 값만
돌려준다. 협력자가 없다는 것은 상태가 없다는 뜻이지 클래스가 아니라는 뜻이 아니다(Service
부품 §1 — 협력자 없어도 클래스로 둔다, 2026-08-25 결정).

- `addresses_of`: 그 허브에 보낼 목록 — 폐기 제외·canonical 소문자·정렬.
- `limit_for`: capacity 규칙(§3 D7) 한 곳. 이 메서드 밖에서 이 판정을 반복하지 않는다.
- `build_publish`: 발행 메시지 조립. 개수 초과는 여기서 걸러 `HUB_NODE_LIMIT_EXCEEDED`.
- `is_in_sync`: 계산한 목록과 허브가 마지막으로 보고한 것이 맞아떨어지는가(3단계 GET 이
  쓸 `in_sync` 계산). 판정을 GET 유즈케이스가 아니라 이 한 곳에 두는 이유는 "맞아떨어진다"의
  뜻(주소 동일 + phase 가 `applied_saved`)이 도메인 규칙이지 표현 규칙이 아니기 때문이다 —
  대시보드 말고 다른 창구(예: 운영 스크립트)가 같은 질문을 물어도 같은 답이 나와야 한다.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device.values.hub_whitelist_report import HubWhitelistReport
from app.core.domain.models.device.values.mac_address import MacAddress
from app.core.ports.contracts.hub_whitelist import WhitelistReplaceMessage

# 계약(mqtt-transport.md) — "The app maximum is 12 addresses". 실제 한도는
# `min(HARD_LIMIT, capacity)`(§3 D7).
_HARD_LIMIT = 12
_APPLIED_PHASE = "applied_saved"


class NodeMacView(BaseModel):
    """`addresses_of` 가 받는 노드 한 대의 최소 투영 — MAC 과 폐기 여부만 안다.

    `NodeRepository` 가 이미 폐기 안 된 노드만 canonical 대문자로 걸러 돌려주므로
    (`list_active_macs`), 운영 경로에서는 이 뷰가 전부 `is_retired=False` 로 채워진다.
    그래도 이 판정 함수 자체는 폐기 여부를 **다시 재는 순수 함수로 둔다** — 그래야 이
    서비스 하나만으로 "폐기 제외" 규칙을 단위 테스트로 잴 수 있고(포트 뒤 SQL 을 다시
    빌릴 필요가 없다), 목록 계산 경로가 늘어나도(예: 캐시를 하나 더 두는 날) 이 규칙이
    새 경로마다 또 살아 있어야 한다.
    """

    model_config = ConfigDict(frozen=True)

    mac_address: str
    is_retired: bool = False


class HubWhitelistService:
    """허브에 보낼 화이트리스트를 계산하고, 그 발행 메시지를 조립한다."""

    def addresses_of(self, members: tuple[NodeMacView, ...]) -> tuple[str, ...]:
        """이 허브에 보낼 주소 목록 — 폐기 안 된 것만 · canonical 소문자 · 정렬.

        표기가 어긋난 값(대문자·소문자 혼용, 콜론 없음)이 섞여 들어와도 `MacAddress` 가
        canonical 로 접은 뒤 소문자로 다시 편다 — 계약(§2.1)이 "소문자로 정규화한 뒤
        정렬·중복검사·저장을 한다"고 못박아서다.
        """
        alive = (m for m in members if not m.is_retired)
        lowered = {MacAddress(value=m.mac_address).value.lower() for m in alive}
        return tuple(sorted(lowered))

    def limit_for(self, report: HubWhitelistReport | None) -> int:
        """capacity 규칙(§3 D7) — 이 한 곳에서만 판정한다.

        보고 자체가 없거나 `capacity` 를 안 실었으면 12(기본 상한). 값이 있으면
        `min(12, capacity)`. `capacity=0` 이면 한도도 0 이라 빈 목록만 발행 가능하다 —
        `max(0, …)` 이 음수 capacity(있을 수 없지만 원문을 강제로 검증하지 않으므로
        방어) 를 0 으로 접는다.
        """
        if report is None or report.capacity is None:
            return _HARD_LIMIT
        return min(_HARD_LIMIT, max(0, report.capacity))

    def build_publish(
        self,
        addresses: tuple[str, ...],
        *,
        limit: int,
        now: datetime,
    ) -> WhitelistReplaceMessage:
        """발행 메시지를 조립한다. 개수가 한도를 넘으면 발행 자체를 거절한다.

        `revision`·`request_id` 는 저장하지 않고 **발행하는 순간의 Unix 초**를 그대로 쓴다
        (§3 D2) — 그래서 둘은 항상 같은 값이다. 같은 초 안에 두 번 불러도 같은 값을
        낸다(§3 D2 의 명시된 한계 — 그 초 안에서 서로 다른 목록으로 두 번 발행하면 허브가
        두 번째를 conflict 로 거절할 수 있다. 이 서비스는 그 재시도를 책임지지 않는다).

        Raises:
            AppException(DeviceErrorCode.HUB_NODE_LIMIT_EXCEEDED): `len(addresses) > limit`.
        """
        if len(addresses) > limit:
            raise AppException(DeviceErrorCode.HUB_NODE_LIMIT_EXCEEDED)
        revision = int(now.timestamp())
        return WhitelistReplaceMessage(request_id=revision, revision=revision, addresses=addresses)

    def is_in_sync(self, addresses: tuple[str, ...], report: HubWhitelistReport | None) -> bool:
        """계산한 목록이 허브가 마지막으로 적용했다고 보고한 것과 맞아떨어지는가.

        둘 다 참이어야 한다 — **주소가 같다** (`report.applied_addresses == addresses`) 그리고
        **phase 가 `applied_saved`** 다. phase 가 다르면(`rejected`·`busy_commands`·
        `recovery_required`·아직 처리 전 등) 주소가 우연히 같아 보여도 허브가 그 상태를
        "적용 완료"로 확정하지 않은 것이므로 맞아떨어진다고 말하지 않는다.

        보고 자체가 없으면(허브가 한 번도 알려오지 않음) 무조건 `False` 다 — "아직 모른다"를
        "맞다"로 접으면 실제로는 안 맞는 허브가 화면에서 맞는 것처럼 보인다.
        """
        if report is None:
            return False
        return report.phase == _APPLIED_PHASE and report.applied_addresses == addresses
