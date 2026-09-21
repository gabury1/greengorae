"""존 모드 조회 포트(질의 계약) — 매장의 존 전부와 그 존이 지금 도는 모드."""

from datetime import datetime
from typing import Protocol, runtime_checkable
from uuid import UUID

from app.core.ports.contracts.zone import ZoneWithModeView


# runtime_checkable: 구조적 타이핑(덕 타이핑)이라 어댑터가 명시적 상속 없이도
# 이 계약을 만족하는지 isinstance로 런타임 검증 가능 — DI 배선 시 계약 위반 조기 발견용.
@runtime_checkable
class ZoneModeQueries(Protocol):
    def find_modes_by_store(self, *, store_id: UUID, now: datetime) -> list[ZoneWithModeView]:
        """그 매장의 존 전부 + 각 존이 `now` 시점에 도는 모드와 다음 전환 시각.

        **존이 주어다.** 지시가 하나도 없는 존도 목록에 뜨고, 그때 모드는 `AUTO` ·
        `effective_at` 은 `None` 이다 — 존이 태어나면 그 상태이고(행 0개가 정상), 지시가 있는
        존만 내면 화면이 *"모드를 모르는 존"* 과 *"자동으로 도는 존"* 을 구분하지 못한다.
        기본값 `AUTO` 의 정본은 도메인(`ZoneModeService.resolve_mode`)이고 구현이 같은
        규칙을 쓴다.

        접힌(INACTIVE) 존도 포함한다 — 거르는 축을 여기서 안 여는 이유는 형제 조회 포트
        (`ZoneQueries.find_zones_with_aircons`)와 같다(오늘 거르는 화면이 없다).

        `ZoneWithModeView.until` 은 **그 존의 다음 미래 지시**가 효력을 갖는 시각이다 —
        화면의 *"20:00 까지 수동"* 이 그 값이고, 예약이 없으면 `None`(*"해제할 때까지"*)이다.
        모드를 보고 접지 않는다: `AUTO` 인 존에도 미래 지시가 있을 수 있고, 무엇을 그릴지는
        화면이 정한다.

        정렬은 존이 만들어진 차례다(`zones.created_at`) — 형제 조회 포트와 같은 순서라
        두 화면이 같은 매장의 존을 다른 차례로 그리지 않는다.

        Args:
            store_id: 매장 경계. **키워드 전용·기본값 없음**이다(fail-open 금지).
            now: 판정 시각. tz-aware 여야 한다. 이 값 하나로 *"지금 모드"* 와 *"다음 전환"*
                이 함께 갈리므로, 두 물음이 다른 시각을 보면 목록 안에서 과거와 미래가
                어긋난다.
        Returns:
            존별 투영 목록. 존이 없으면 빈 목록이고 **매장이 없어도 빈 목록**이다 — 존재
            판정은 이 슬롯의 일이 아니다(형제 조회 포트와 같은 계약: 조회는 예외 없이
            패스스루).
        """
        ...
