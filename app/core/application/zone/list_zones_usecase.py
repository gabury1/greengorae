"""application · Usecase — 매장의 존 목록(각 존의 배정 에어컨 포함)을 조회한다."""

from uuid import UUID

from app.core.application.zone.result.zone_detail_result import ZoneDetailResult
from app.core.domain.services.zone.zone_service import ZoneService


class ListZonesUsecase:
    """한 매장의 존 전부를 각자의 배정 에어컨과 함께 화면 모양으로 낸다."""

    def __init__(self, zone_service: ZoneService):
        # 도메인 서비스를 주입받아 보관(직접 저장소를 만들지 않음) — 의존성 역전 유지.
        self.zone_service = zone_service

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
            존 상세의 목록. 정렬은 생성순이다(저장소가 정한다).
        """
        return [ZoneDetailResult.of(view) for view in self.zone_service.list_by_store(store_id)]
