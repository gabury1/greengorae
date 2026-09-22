"""application · Usecase — 존 하나와 거기 배정된 에어컨을 화면 모양으로 낸다."""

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
