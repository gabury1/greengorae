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

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device.values.hub_whitelist_report import HubWhitelistReport
from app.core.domain.models.device.values.mac_address import MacAddress
from app.core.ports.contracts.hub_whitelist import UINT32_MAX, NodeMacView, WhitelistReplaceMessage

# 계약(mqtt-transport.md) — "The app maximum is 12 addresses". 실제 한도는
# `min(HARD_LIMIT, capacity)`(§3 D7).
_HARD_LIMIT = 12
_APPLIED_PHASE = "applied_saved"


class HubWhitelistService:
    """허브에 보낼 화이트리스트를 계산하고, 그 발행 메시지를 조립한다."""

    def addresses_of(self, members: tuple[NodeMacView, ...]) -> tuple[str, ...]:
        """이 허브에 보낼 주소 목록 — 폐기 안 된 것만 · canonical 소문자 · 정렬.

        **폐기 제외 판정이 사는 유일한 자리다.** 저장소(`NodeRepository.list_member_macs`)는
        폐기 여부를 안 거르고 원문 그대로(`NodeMacView.retired`) 돌려준다 — 판정이 SQL 과
        도메인 두 곳에 갈리는 것을 막으려는 2단계 정리다(2026-09-21).

        표기가 어긋난 값(대문자·소문자 혼용, 콜론 없음)이 섞여 들어와도 `MacAddress` 가
        canonical 로 접은 뒤 소문자로 다시 편다 — 계약(§2.1)이 "소문자로 정규화한 뒤
        정렬·중복검사·저장을 한다"고 못박아서다.
        """
        alive = (m for m in members if not m.retired)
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
        **phase 가 `applied_saved`** 다. phase 가 다르면(`rejected`·`failed`·
        `recovery_required`·아직 처리 전인 `unconfigured`·`restored`·`received`·`accepted`
        등, 계약의 phase 8종 중 `applied_saved` 를 뺀 나머지) 주소가 우연히 같아 보여도
        허브가 그 상태를 "적용 완료"로 확정하지 않은 것이므로 맞아떨어진다고 말하지 않는다.
        NOTE 최종 검수 정정 — `busy_commands` 는 `phase` 값이 아니라 `error_stage` 값이다
        (mqtt-transport.md §Whitelist configuration status). 이전 버전 docstring 이 이
        둘을 섞어 phase 예시에 넣었었다.

        보고 자체가 없으면(허브가 한 번도 알려오지 않음) 무조건 `False` 다 — "아직 모른다"를
        "맞다"로 접으면 실제로는 안 맞는 허브가 화면에서 맞는 것처럼 보인다.

        NOTE **최종 검수 정정(D) — 비교할 때만 소문자·정렬로 접는다.** `report.applied_addresses`
        는 허브가 보낸 원문 그대로다(`HubWhitelistReport.from_raw` 가 강한 스키마로
        재포장하지 않는다) — 계약(§2.1)은 소문자 정규화를 요구하지만, 실제 허브(펌웨어
        버그·옛 버전)가 대소문자를 안 지켜 보낼 수 있다. `addresses`(이 서비스가 계산한
        `desired`)는 이미 `addresses_of` 가 소문자·정렬로 접었으므로, 그 값과 그대로
        비교하면 표기만 다른데 "안 맞다"로 잘못 판정한다. `reported` 원문(GET 응답)은 이
        정규화를 안 거친다 — 그건 관측 그대로를 보여주는 자리라서다(§3 D3).
        """
        if report is None:
            return False
        if report.applied_addresses is None:
            return False
        normalized_applied = tuple(sorted(addr.lower() for addr in report.applied_addresses))
        return report.phase == _APPLIED_PHASE and normalized_applied == addresses
