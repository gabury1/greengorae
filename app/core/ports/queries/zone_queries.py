"""존 조회 포트(질의 계약) — 엔티티 하나로 답할 수 없는 투영만 진다.

정본 포트(`ports.repositories.zone_repository`)가 엔티티를 주고받는 자리라면, 여기는
존 + 배정 에어컨을 한 덩이로 내는 조인 투영이 온다.

- 구현체는 `PostgresZoneQueries`(outbound 어댑터) — 정본 구현(`PostgresZoneRepository`)과
  **파일이 갈려 있다.** import-linter 독립성 계약이 파일 단위라 서로 import 하지 않고,
  둘이 공유하는 행→엔티티 변환은 `persistence/support/zone_row_converters.py` 에 있다
  (device 갈래가 먼저 밟은 길이다).
- 반환 read model 은 `app.core.ports.contracts.zone` 에 있다.

**경계 인자가 위치 인자다.** 정본 포트는 경계를 맨 앞 키워드 전용으로 두지만
(`store_scope.py` 의 "인자 순서" 절), 조회 포트는 아직 그 전환을 안 했다 —
`DeviceQueries.find_aircons_with_nodes(store_id)` 와 같은 모양을 유지한다. 여기만 다른
철자를 쓰면 조회 갈래 안에서 규약이 갈린다. 옮기는 것은 조회 포트 전체를 함께 보는 별건이다
(`tests/unit/test_orm_conventions.py` 의 경계 스캐너가 `ports/queries/` 를 아직 안 보는 것도
같은 이유다).
"""

from typing import Optional, Protocol, runtime_checkable
from uuid import UUID

from app.core.ports.contracts.zone import ZoneWithAirconsView


# runtime_checkable: 구조적 타이핑(덕 타이핑)이라 어댑터가 명시적 상속 없이도
# 이 계약을 만족하는지 isinstance로 런타임 검증 가능 — DI 배선 시 계약 위반 조기 발견용.
@runtime_checkable
class ZoneQueries(Protocol):
    def find_zones_with_aircons(self, store_id: UUID) -> list[ZoneWithAirconsView]:
        """그 매장의 존 전부 + 각 존에 배정된 에어컨.

        접힌(INACTIVE) 존도 포함한다 — 거르는 축을 여기서 안 여는 이유는 정본
        `find_all` 과 같다(오늘 거르는 화면이 없다). 읽는 쪽이 접힌 존을 빼려면
        `ZoneWithAirconsView.zone.status` 로 견준다 — 이 투영은 상태 문자열이 아니라 `Zone`
        엔티티를 통째로 실어 오므로, 어휘에 술어를 두지 않아도 판정 자리가 하나로 남는다
        (`ZoneStatus` 모듈 docstring).

        존이 없으면 빈 목록이다. **매장이 없어도 빈 목록**이다 — 존재 판정은 이 슬롯의
        일이 아니다(형제 조회 포트와 같은 계약: 조회는 예외 없이 패스스루).
        """
        ...

    def find_zone_with_aircons(self, store_id: UUID, zone_id: UUID) -> Optional[ZoneWithAirconsView]:
        """존 하나 + 배정 에어컨. 없거나 타 매장 소유면 `None`.

        정본 `find` 와 겹쳐 보이지만 다른 것을 돌려준다 — 저쪽은 `Zone` 엔티티 하나이고
        여기는 조인 투영이다. 상세 화면이 쓰는 것은 이쪽이다.
        """
        ...
