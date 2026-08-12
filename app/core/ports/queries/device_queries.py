"""장치 조회 포트(질의 계약) — 엔티티 하나로 답할 수 없는 투영만 진다.

정본 포트(`ports.repositories.{aircon,hub,node,device}_repository`)가 엔티티를
주고받는 자리라면, 여기는 부모+자식을 한 덩이로 내는 조인 투영이 온다
(에어컨+노드, 허브+노드), 그리고 물건에 배치 사실을 얹은 재고 목록(대장+매장)이 온다.

- 구현체는 PostgresDeviceQueries(outbound 어댑터) — 정본 구현(PostgresAirconRepository·
  PostgresHubRepository·PostgresNodeRepository·PostgresDeviceRepository)과 파일이 갈려
  있다(import-linter 독립성 계약이 파일 단위라 서로 import 하지 않는다).
- 반환 read model은 app.core.ports.contracts.composite·app.core.ports.contracts.device에 있다.
"""

from typing import Optional, Protocol, runtime_checkable
from uuid import UUID

from app.core.domain.models.device.enums.device_type import DeviceType
from app.core.ports.contracts.composite import AirconWithNodesView, HubWithNodesView
from app.core.ports.contracts.device import DeviceInventoryPageView


# runtime_checkable: 구조적 타이핑(덕 타이핑)이라 어댑터가 명시적 상속 없이도
# 이 계약을 만족하는지 isinstance로 런타임 검증 가능 — DI 배선 시 계약 위반 조기 발견용.
@runtime_checkable
class DeviceQueries(Protocol):
    def find_aircons_with_nodes(self, store_id: UUID) -> list[AirconWithNodesView]: ...

    def find_aircon_with_nodes(
        self,
        store_id: UUID,
        aircon_id: UUID,
    ) -> Optional[AirconWithNodesView]: ...

    def find_hub_with_nodes(
        self,
        store_id: UUID,
        hub_id: UUID,
    ) -> Optional[HubWithNodesView]: ...

    def list_devices(
        self,
        *,
        device_type: Optional[DeviceType] = None,
        deployed: Optional[bool] = None,
        retired: bool = False,
        limit: int = 50,
    ) -> DeviceInventoryPageView:
        """기기 대장 재고 목록 한 페이지 — 걸러 자른 줄들과 필터 적용 후 전체 건수.

        **매장 경계 인자가 없다.** `devices` 에 `store_id` 컬럼이 없고 물건은 배치보다 오래
        산다 — 매장은 이 목록이 조인으로 *알아내는* 사실이지 좁히는 축이 아니다(정본 포트
        `device_repository.py` 의 "매장 경계 인자가 없다").

        **어휘를 그대로 받는다.** `device_type` 은 문자열이 아니라 `DeviceType` 이다 —
        문자열로 받으면 이 계약이 어떤 값이 오는지 말하지 않게 되고, 거르는 값이 오타여도
        조용히 0행이 된다.

        Args:
            device_type: 종류 필터. None 이면 안 거른다.
            deployed: 배치 여부 필터. **배치 줄(`hubs`/`nodes`)의 존재**로 판정한다 —
                True 면 나가 있는 것만, False 면 창고에 있는 것만, None 이면 안 거른다.
            retired: 폐기 필터. 기본 False 는 **보유 중만**이다(설계문서 *"`retired_at` 은
                기본 제외"*). True 면 폐기된 것만. ⛔ *"둘 다"* 는 안 연다 — 오늘 그 축을
                부르는 화면이 없고, 점유자 0인 슬롯을 미리 파면 그 뜻이 굳지 않는다.
            limit: 한 페이지 크기.

        Returns:
            `items`(잘라낸 페이지)와 `total`(필터 적용 후 전체 건수). 걸리는 것이 없으면
            빈 목록과 0 이다.
        """
        ...
