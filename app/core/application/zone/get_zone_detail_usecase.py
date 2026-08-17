"""application · Usecase — 존 하나와 거기 배정된 에어컨을 화면 모양으로 낸다.

**부재를 예외로 말하는 자리가 여기다 — 존 갈래 전체의 근거를 이 파일에 적는다.**
저장소 포트(`ports/repositories/zone_repository.py`)와 조회 포트(`ports/queries/zone_queries.py`)
는 없는 존을 `None`/`False` 로 돌려준다. 그것을 `AppException(ZONE_NOT_FOUND)` 로 접는 것은
**창구(유즈케이스)** 의 일이다. 갈래가 둘 있는데 이쪽을 골랐다:

- 포트에서 던지기(형제 `AirconRepository` 의 모양) — 안 고른 이유는 그 전환이 포트 다섯 슬롯
  (`create`·`find`·`find_all`·`update`·`delete`) · 어댑터 · conftest 대역 · 계약 테스트를 한
  판에 뒤집어야 해서다. 오늘 그 전환의 이득은 없다.
- **라우터에서 던지기**(형제 `get_aircon_detail` 라우트의 모양) — 안 고른 이유는 라우터가
  *"업무 판정은 하나도 지지 않는다"* 고 자기 docstring 에 적어 뒀기 때문이다. 저쪽은 그
  약속이 이미 깨진 자리이고, 새 갈래가 그것을 베끼면 깨진 쪽이 다수가 된다.

그래서 **번역이 필요한 존 유즈케이스는 전부 자기 안에서 번역한다** — 라우터는 경로·본문만
나른다. 존 유즈케이스는 일곱인데(`create`·`update`·`delete`·`assign`·`detach`·`get_detail`·
`list`) 그중 여섯이 번역하고, `ListZonesUsecase` 만 아무 예외도 안 낸다: 목록에는 부재가
없어 빈 리스트가 정상 답이기 때문이다(없는 매장도 빈 목록 — 그 슬롯 docstring).
"""

from uuid import UUID

from app.common.error import AppException, ZoneErrorCode
from app.core.application.zone.result.zone_detail_result import ZoneDetailResult
from app.core.ports.queries.zone_queries import ZoneQueries


class GetZoneDetailUsecase:
    """존 하나와 거기 배정된 에어컨을 화면 모양으로 낸다."""

    def __init__(self, zone_queries: ZoneQueries):
        # 조회 포트를 직접 받는다 — 얹을 판정이 없어 도메인 서비스를 지나지 않는다
        # (`ZoneService` 모듈 docstring).
        self.zone_queries = zone_queries

    def execute(self, store_id: UUID, zone_id: UUID) -> ZoneDetailResult:
        """존 하나를 배정 에어컨과 함께 낸다.

        1. 매장 경계 안에서 존과 배정 에어컨을 조회한다.
        2. 없으면 404 로 접는다 — 조회 포트가 값으로 말한 부재를 여기서 어휘로 옮긴다.
        3. 결과 타입으로 옮긴다.

        Args:
            store_id: 매장 경계. 조회에 함께 넘겨 남의 매장 존 조회를 막는다.
            zone_id: 조회할 존.

        Returns:
            존 상세와 배정 에어컨. 배정 0대인 존이면 `aircons` 가 빈 목록이다.

        Raises:
            AppException(ZoneErrorCode.ZONE_NOT_FOUND): 그 매장에 없는 존일 때. 남의 매장
                존과 아예 없는 존을 가르지 않는다 — 가르면 id 실재 여부가 새어 나간다.
        """

        # 1 매장 경계 안에서 존과 배정 에어컨을 조회한다.
        view = self.zone_queries.find_zone_with_aircons(store_id, zone_id)

        # 2 부재를 어휘로 옮긴다.
        if view is None:
            raise AppException(ZoneErrorCode.ZONE_NOT_FOUND)

        # 3 결과 타입으로 옮긴다 — 조회 뷰를 그대로 흘리면 엔티티 필드가 곧 API 계약이 된다.
        return ZoneDetailResult.of(view)
