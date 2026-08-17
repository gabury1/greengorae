"""application · Usecase — 매장의 존 목록(각 존의 배정 에어컨 포함)을 조회한다."""

from uuid import UUID

from app.core.application.zone.result.zone_detail_result import ZoneDetailResult
from app.core.ports.queries.zone_queries import ZoneQueries


class ListZonesUsecase:
    """한 매장의 존 전부를 각자의 배정 에어컨과 함께 화면 모양으로 낸다."""

    def __init__(self, zone_queries: ZoneQueries):
        # 조회 포트를 직접 받는다 — 얹을 판정이 없어 도메인 서비스를 지나지 않는다
        # (`ZoneService` 모듈 docstring). 구현체는 배선이 정한다(의존성 역전 유지).
        self.zone_queries = zone_queries

    def execute(self, store_id: UUID) -> list[ZoneDetailResult]:
        """매장의 존 전부를 각자의 배정 에어컨과 함께 화면 모양으로 낸다.

        1. 매장의 존을 배정 에어컨까지 묶어 조회한다.
        2. 하나씩 결과 타입으로 옮긴다.

        존이 없는 매장은 빈 목록이다 — 정상이라 예외로 올리지 않는다. **없는 매장도 빈
        목록**이다: 존재 판정은 조회 갈래의 일이 아니다(`ZoneQueries` 계약).

        접힌(INACTIVE) 존도 함께 나간다. 거르는 축을 안 여는 것은 오늘 거르는 화면이 없어서고,
        읽는 쪽이 빼려면 `status` 로 판정한다.

        Args:
            store_id: 목록의 경계가 되는 매장.

        Returns:
            존 상세의 목록. 정렬은 생성순이다 — 정하는 것은 조회 어댑터
            `PostgresZoneQueries.find_zones_with_aircons` 이고(`zones.created_at` 오름차순),
            이 유즈케이스는 `ZoneRepository` 를 아예 안 만진다.
        """
        return [ZoneDetailResult.of(view) for view in self.zone_queries.find_zones_with_aircons(store_id)]
