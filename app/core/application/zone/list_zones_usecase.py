"""application · Usecase — 매장의 존 목록(각 존의 배정 에어컨 포함)을 조회한다."""

from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.core.application.zone.result.zone_detail_result import ZoneDetailResult
from app.core.ports.queries.zone_queries import ZoneQueries


class ZoneListResult(BaseModel):
    """존 목록이 응용을 떠나는 모양.

    NOTE 배열을 응답 루트로 내보내지 않는다. `data` 가 배열이면 나중에 무엇도 못 붙인다
    — 총건수·커서·집계를 더하는 순간 응답 모양이 바뀌어 클라이언트가 깨진다. 봉투를
    씌워 두면 그 추가가 무해하다. 형제 `DeviceListResult`(재고 목록)가 같은 이유로
    봉투이고, `ListWorkOrdersUsecase` 는 배열을 그대로 내보낸 자리를 `HACK` 으로
    자백해 뒀다.

    NOTE `total` 은 두지 않는다. 이 조회에는 잘림이 없어(`ZoneQueries` 도 어댑터도
    `limit` 을 받지 않는다) 그 값이 `len(items)` 와 항상 같다 — 지금 넣으면 쓰이지 않는
    칸이 하나 서는 것이고, 페이지네이션이 생기는 날 더하는 것이 무해하다.
    `StoreListResult` 가 같은 이유로 `items` 만 든다.

    돌려주는 유즈케이스가 이 파일 하나뿐이라 여기 산다(Result 규율의 "자리").
    """

    # 응답 본문 그 자체다 — 라우터가 이 타입을 그대로 통과시킨다.
    model_config = ConfigDict(frozen=True)

    items: list[ZoneDetailResult]  # 매장의 존 전부. 없으면 빈 리스트


class ListZonesUsecase:
    """한 매장의 존 전부를 각자의 배정 에어컨과 함께 화면 모양으로 낸다."""

    def __init__(self, zone_queries: ZoneQueries):
        # 조회 포트를 직접 받는다 — 얹을 판정이 없어 도메인 서비스를 지나지 않는다
        # (`ZoneService` 모듈 docstring). 구현체는 배선이 정한다(의존성 역전 유지).
        self.zone_queries = zone_queries

    def execute(self, store_id: UUID) -> ZoneListResult:
        """매장의 존 전부를 각자의 배정 에어컨과 함께 화면 모양으로 낸다.

        1. 매장의 존을 배정 에어컨까지 묶어 조회한다.
        2. 하나씩 결과 타입으로 옮겨 봉투에 담는다.

        존이 없는 매장은 빈 목록이다 — 정상이라 예외로 올리지 않는다. **없는 매장도 빈
        목록**이다: 존재 판정은 조회 갈래의 일이 아니다(`ZoneQueries` 계약).

        접힌(INACTIVE) 존도 함께 나간다. 거르는 축을 안 여는 것은 오늘 거르는 화면이 없어서고,
        읽는 쪽이 빼려면 `status` 로 판정한다.

        Args:
            store_id: 목록의 경계가 되는 매장.

        Returns:
            존 상세를 담은 봉투. `items` 의 정렬은 생성순이다 — 정하는 것은 조회 어댑터
            `PostgresZoneQueries.find_zones_with_aircons` 이고(`zones.created_at` 오름차순),
            이 유즈케이스는 `ZoneRepository` 를 아예 안 만진다.
        """
        return ZoneListResult(
            items=[ZoneDetailResult.of(view) for view in self.zone_queries.find_zones_with_aircons(store_id)]
        )
