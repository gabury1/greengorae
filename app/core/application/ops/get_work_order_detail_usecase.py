"""application · Usecase — 설치 작업서 상세 조회.

작업서 한 건을 배정 장치까지 펴서 낸다. 판정은 하나뿐이다 — 투영이 비면 404 로 올린다.
쓰기가 없어 트랜잭션 경계도 열지 않는다.

- 조회 포트의 `None` 은 고장이 아니라 정상 흐름(미존재)이라, 그것을 도메인 에러로 올리는
  것이 이 유즈케이스가 지는 유일한 몫이다.
"""

from uuid import UUID

from app.common.error import AppException, OpsErrorCode
from app.core.application.ops.result.work_order_detail_result import WorkOrderDetailResult
from app.core.ports.queries.work_order_queries import WorkOrderQueries


class GetWorkOrderDetailUsecase:
    def __init__(self, work_order_queries: WorkOrderQueries):
        self.work_order_queries = work_order_queries

    def execute(self, *, work_order_id: UUID) -> WorkOrderDetailResult:
        """작업서 한 건의 상세를 채널 밖 모양으로 낸다.

        1. `WorkOrderQueries.get_work_order_detail` 로 상세 투영을 읽는다
        2. 투영이 비면(미존재) WORK_ORDER_NOT_FOUND 로 승격한다
        3. 투영을 `WorkOrderDetailResult` 로 옮겨 담아 돌려준다

        Args:
            work_order_id: 조회할 작업서 id. 존재 여부는 여기서 판정한다.
        Returns:
            해당 작업서의 상세. 배정 장치가 없으면 `devices` 는 빈 리스트다.
        Raises:
            AppException(OpsErrorCode.WORK_ORDER_NOT_FOUND): 그 id 의 작업서가 없을 때.
        """

        # 1 상세 투영을 읽는다.
        detail = self.work_order_queries.get_work_order_detail(work_order_id)

        # 2 비어 있으면 거절한다 — 포트의 None 은 정상 흐름(미존재)이라 여기서 승격한다.
        if detail is None:
            raise AppException(OpsErrorCode.WORK_ORDER_NOT_FOUND)

        # 3 채널 밖 모양으로 옮겨 담는다.
        return WorkOrderDetailResult.of(detail)
