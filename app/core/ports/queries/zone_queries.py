"""존 조회 포트(질의 계약) — 엔티티 하나로 답할 수 없는 투영만 진다."""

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

    def find_zones_with_aircons_for_stores(
        self, store_ids: list[UUID]
    ) -> dict[UUID, list[ZoneWithAirconsView]]:
        """여러 매장의 `find_zones_with_aircons` 를 한 번에 — 매장 → 그 매장의 존 목록.

        매장마다 단건판과 같은 목록(같은 차례)이다. 존이 없는 매장은 키가 없다 — 부르는
        쪽은 `get(store_id, [])` 로 읽는다. 5분 틱이 매장 묶음마다 한 번 부른다.
        """
        ...

    def find_zone_with_aircons(self, store_id: UUID, zone_id: UUID) -> Optional[ZoneWithAirconsView]:
        """존 하나 + 배정 에어컨. 없거나 타 매장 소유면 `None`.

        정본 `find` 와 겹쳐 보이지만 다른 것을 돌려준다 — 저쪽은 `Zone` 엔티티 하나이고
        여기는 조인 투영이다. 상세 화면이 쓰는 것은 이쪽이다.
        """
        ...
