"""ports · View — 기기 대장이 **배치에 물어야 아는 것**들의 조회 투영."""

from typing import Optional
from uuid import UUID

from pydantic import BaseModel

from app.core.domain.models.device.device import Device


class DeviceInventoryView(BaseModel):
    """재고 목록 한 줄 — 대장 한 줄과 그 물건이 나가 있는 매장."""

    # 저장값 그대로의 엔티티. 배치가 아니라 물건 자신의 사실만 들어 있다.
    device: Device
    # 배치 줄(`hubs`/`nodes`)을 타고 닿은 매장. **둘 다 비면 매장을 모른다는 뜻**이고,
    # 그 사유는 둘이다 — (a) 배치 줄이 아예 없다(창고), (b) 배치 줄은 있는데 그 허브가
    # 아직 어느 매장에도 안 붙었다. 지금 API 는 그 둘을 가르지 않는다.
    store_id: Optional[UUID] = None
    store_name: Optional[str] = None


class DevicePlacementView(BaseModel):
    """물건 하나가 **지금 어디에 배치돼 있나** — 있으면 이 모양, 없으면 아예 `None`.

    `DeviceQueries.find_device_placement` 가 만든다. 위 재고 목록 투영과 축이 다르다:
    저쪽은 "여러 물건에 매장을 얹은 한 페이지"고 이쪽은 **한 물건의 배치 줄 자체**다.
    삭제·폐기를 막을 때 쓰이므로 매장만으로는 부족하다 — 사람이 다음에 할 일이
    *"그 허브 밑에서 떼기"* 라, 어느 허브인지가 함께 있어야 안내가 성립한다(설계 결정 Q3).

    **존재 자체가 판정이다.** `deployed: bool` 을 따로 두지 않는다 — 이 투영이 `None` 이
    아니면 배치돼 있다는 뜻이고, 그 둘을 나눠 담으면 `deployed=False` 인데 매장이 찬
    모양이 타입상 가능해진다.

    - 계산·판정·I/O 를 하지 않는다. validator 를 두지 않는다.
    - **매장 둘은 결측이 정상이다** — 배치 줄은 있는데 그 허브가 아직 어느 매장에도 안
      붙은 상태가 실재한다(`hubs.store_id` 가 nullable 이다). 그때도 배치는 배치라
      삭제·폐기는 막힌다.
    """

    # 그 물건이 물려 있는 허브. 물건이 허브면 자기 자신이고, 노드면 상위 허브다 —
    # 어느 쪽이든 "현장에서 어느 상자를 열어야 하나"에 답한다.
    hub_id: UUID
    hub_name: str
    # 그 허브가 붙어 있는 매장. 안 붙었으면 둘 다 비고, 둘은 항상 함께 비고 함께 찬다.
    store_id: Optional[UUID] = None
    store_name: Optional[str] = None


class DeviceInventoryPageView(BaseModel):
    """재고 목록 한 페이지 — 잘라낸 줄들과 **필터 적용 후** 전체 건수.

    건수를 함께 세는 것은 잘림을 알리기 위해서다. `items` 만 주면 상한에 딱 닿은 응답을
    받은 쪽이 그게 전부인지 잘린 것인지 못 가른다(설계 결정 D8).
    """

    items: list[DeviceInventoryView] = []
    total: int = 0
