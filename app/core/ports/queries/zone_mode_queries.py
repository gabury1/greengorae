"""존 모드 조회 포트(질의 계약) — 매장의 존 전부와 그 존이 지금 도는 모드.

정본 포트(`ports.repositories.zone_operation_mode_repository`)가 지시 엔티티를 하나씩
주고받는 자리라면, 여기는 **존 N개의 현재 모드를 한 번에** 내는 조인 투영이 온다. 존마다
*"앞선 마지막 살아 있는 지시"* 를 골라야 하므로 정본으로는 안 된다 — 존 목록을 읽고 존마다
`find_effective` 를 부르면 N+1 이고, 그 N 은 화면이 그리는 존 수 그대로다.

**기존 `ZoneQueries` 에 얹지 않는다.** 그 파일이 적어 뒀다 — *"import-linter 독립성 계약이
파일 단위"* 다. 축을 얹으면 그 계약 노드 하나가 존 조회와 모드 조회를 함께 뜻하게 되고,
둘 중 하나가 남의 어댑터를 import 해도 계약이 그것을 교차로 못 본다. 파일이 갈려 있어야
그 검사가 성립한다.

- 구현체는 `PostgresZoneModeQueries`(outbound 어댑터) — 정본 구현
  (`PostgresZoneOperationModeRepository`)과 **파일이 갈려 있다.** 서로 import 하지 않는다
  (`PostgresZoneQueries` ↔ `PostgresZoneRepository` 가 같은 자리·같은 근거).
- 반환 read model 은 `app.core.ports.contracts.zone` 에 있다.

**경계 인자가 키워드 전용이다.** 형제 조회 포트(`ZoneQueries`)는 위치 인자를 유지하는데
(그 파일 docstring 의 "경계 인자가 위치 인자다" 절 — 조회 갈래 전체를 함께 옮기는 것은
별건이다), 이 포트는 `FeedbackQueries.list_recent_event_sources` 쪽 철자를 따른다. 인자가
둘이고 **둘 다 조회 결과를 바꾸는 축**이라(`now` 가 판정 시각이다) 위치로 세면 순서가 곧
의미가 되고, 그 둘을 바꿔 부르는 것이 문법적으로 가능해진다.
"""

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
        기본값 `AUTO` 의 정본은 도메인(`zone_mode_service.resolve_mode`)이고 구현이 같은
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
