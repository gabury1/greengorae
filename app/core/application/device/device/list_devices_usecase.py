"""application · Usecase — 기기 대장 재고 목록을 종류·배치·폐기로 좁혀 한 페이지 돌려준다.

조건을 조회 포트로 넘기고, 돌아온 투영을 한 페이지 분량의 Result 로 옮긴다.

- 밟는 순서: 필터·상한을 `DeviceQueries.list_devices` 로 넘긴다 → 돌아온 투영을 Result 로
  옮긴다. 필터·정렬·자르기·건수 세기는 그쪽 SQL 이 진다.
- 규칙을 맡길 도메인 서비스가 없다. 재고 목록은 배치(`hubs`/`nodes`)와 매장을 조인한
  투영이라 정본 포트가 못 주고(그 포트 `find_all` 의 NOTE), 이 유즈케이스가 지는 것은
  조건을 넘기고 모양을 옮기는 순서뿐이다.
- 트랜잭션을 열지 않는다. 조회뿐이다.
- **감사를 안 남긴다.** 조회는 아무것도 바꾸지 않아 "누가 무엇을 했나" 에 답할 것이 없다
  (`device_audit.py` 의 같은 항목).
"""

from typing import Optional

from pydantic import BaseModel, ConfigDict

from app.core.application.device.result.device_result import DeviceResult
from app.core.domain.models.device.enums.device_type import DeviceType
from app.core.ports.queries.device_queries import DeviceQueries


class DeviceListResult(BaseModel):
    """재고 목록 한 페이지가 응용을 떠나는 모양.

    **봉투를 씌운 것은 잘림을 알리기 위해서다**(설계 결정 D8). 배열을 그냥 내보내면 상한에
    딱 닿은 응답을 받은 쪽이 그게 전부인지 잘린 것인지 못 가른다 — `ListWorkOrdersUsecase`
    가 그 자리를 `HACK` 으로 자백해 놨고, 같은 실수를 여기서 반복하지 않는다.

    돌려주는 유즈케이스가 이 파일 하나뿐이라 여기 산다(Result 규율의 "자리"). 항목 타입만
    `result/` 에 있는 것은 그쪽을 등록 유즈케이스도 돌려주기 때문이다.
    """

    # 응답 본문 그 자체다 — 라우터가 이 타입을 그대로 통과시킨다.
    model_config = ConfigDict(frozen=True)

    items: list[DeviceResult]  # 잘라낸 한 페이지. 조건에 맞는 게 없으면 빈 리스트
    total: int  # **필터 적용 후** 전체 건수. `len(items)` 와 다르다(페이지가 잘렸으므로)


class ListDevicesUsecase:
    """기기 대장 재고 목록 — 종류·배치 여부·폐기 필터 + limit."""

    def __init__(self, device_queries: DeviceQueries):
        self.device_queries = device_queries

    def execute(
        self,
        *,
        device_type: Optional[DeviceType] = None,
        deployed: Optional[bool] = None,
        retired: bool = False,
        limit: int = 50,
    ) -> DeviceListResult:
        """조건으로 좁힌 재고 목록 한 페이지.

        1. 필터와 상한을 그대로 `DeviceQueries.list_devices` 에 넘긴다. 거르기·정렬·자르기와
           건수 세기는 그쪽 SQL 이 진다.
        2. 돌아온 투영을 Result 로 옮긴다 — 화면에 무엇을 실을지는 응용이 정한다.

        Args:
            device_type: 종류 필터. **어휘를 그대로 받는다** — 문자열로 받으면 이 시그니처가
                어떤 값이 오는지 말하지 않게 되고, 오타가 조용히 빈 목록이 된다. None 이면
                안 거른다.
            deployed: 배치 여부. True 면 매장에 나가 있는 것만, False 면 창고에 있는 것만,
                None 이면 안 거른다. 판정은 배치 줄의 존재다(매장 유무가 아니다).
            retired: 폐기 필터. 기본은 **보유 중만**이고, True 면 폐기된 것만 본다.
            limit: 한 페이지 크기.

        Returns:
            잘라낸 페이지와 필터 적용 후 전체 건수.
        """

        # 1 조건을 조회 포트로 넘긴다. 여기서 거르거나 자르지 않는다.
        page = self.device_queries.list_devices(
            device_type=device_type,
            deployed=deployed,
            retired=retired,
            limit=limit,
        )

        # 2 돌아온 투영을 Result 로 옮긴다 — 투영을 그대로 흘리면 엔티티 필드가 곧 API
        #   계약이 된다.
        return DeviceListResult(
            items=[
                DeviceResult.of(item.device, store_id=item.store_id, store_name=item.store_name)
                for item in page.items
            ],
            total=page.total,
        )
