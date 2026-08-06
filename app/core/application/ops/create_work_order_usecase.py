"""application · Usecase — 설치 작업서 생성.

설치 SOP 2단계 말미, 장치 매핑 직후에 불린다. 매장·허브·노드가 서로 맞물리는지 확인하고
엔티티를 세워 작업서와 장치 스냅샷을 한 트랜잭션으로 넣는다. 판정은 하나도 소유하지 않는다 —
값 규칙은 `WorkOrder.schedule` 이, 소속 경계는 조회 술어가 진다.

- **엔티티를 장치 검증 뒤에 세운다.** 앞으로 당기면 매장이 없고 이름도 빈 요청의 답이
  STORE_NOT_FOUND 에서 WORK_ORDER_FIELD_INVALID 로 조용히 바뀐다(2026-07-31 판단 ⓐ).
- **"없다"와 "남의 것이다"는 한 답이다** — 허브·노드 모두 404 다. 남의 매장 장치가 존재한다는
  사실 자체를 상태 코드로 흘리지 않는다(cross-tenant 404). 노드 쪽은 2026-08-06 까지 422
  였고, 그래서 같은 요청이 경합 여부에 따라 뒤집혔다 — 어댑터 쓰기 술어는 404 를 냈다.
- **매장 경계는 조회 술어로 친다.** 무경계로 읽고 파이썬에서 비교하던 것을 걷었다. 그 형태는
  셋을 잃는다: 비교를 빠뜨리면 조용히 통과하고, 남의 매장 허브가 프로세스에 들어오고,
  읽기와 쓰기 사이에 소속이 바뀌면 판정이 낡는다.
- **엔티티가 장치 id 를 안 들고 간다.** 저장되는 자식 행은 장치 행에서 복사한 스냅샷이고,
  그 복사 SELECT 의 WHERE 에 매장 경계 술어가 있다 — 엔티티가 들고 오면 그 술어가 파이썬으로
  올라온다.
- NOTE **같은 거절이 경로에 따라 상태가 갈린다.** 이름·연락처·메모 상한을 DTO(pydantic)가
  걸면 422, 엔티티 팩토리가 걸면 400 이다. wire 경로는 DTO 가 먼저 걸러서 팩토리 거절이
  안 나오고, 팩토리를 그래도 태우는 것은 DTO 를 안 거치는 호출자 때문이다(그쪽의 오늘 답은
  DB CHECK 위반 500 이었다).
"""

from datetime import date, datetime
from typing import Callable, Optional
from uuid import UUID

from app.common.clock import utc_now
from app.common.error import AppException, DeviceErrorCode, OpsErrorCode, StoreErrorCode
from app.core.application.ops.result.work_order_detail_result import WorkOrderDetailResult
from app.core.domain.models.ops.work_order import WorkOrder
from app.core.ports.repositories.hub_repository import HubRepository
from app.core.ports.queries.store_queries import StoreQueries
from app.core.ports.repositories.node_repository import NodeRepository
from app.core.ports.repositories.work_order_repository import WorkOrderRepository


class CreateWorkOrderUsecase:
    def __init__(
        self,
        work_order_repository: WorkOrderRepository,
        hub_repository: HubRepository,
        node_repository: NodeRepository,
        store_queries: StoreQueries,
        clock: Callable[[], datetime] = utc_now,
    ):
        self.work_order_repository = work_order_repository
        self.hub_repository = hub_repository
        self.node_repository = node_repository
        # 존재 판정만 쓴다 — 엔티티를 세우면 재구성 실패가 새 실패 모드로 붙는다
        # (`ports/queries/store_queries.py` 의 `exists` docstring).
        self.store_queries = store_queries
        # NOTE 이 시각은 **저장되지 않는다.** `WorkOrder.schedule` 이 요구하는
        # `created_at`/`updated_at` 을 채우지만 저장소는 그 값을 `.values()` 에 안 넣고
        # `server_default now()`(DB 시계)를 받는다 — 규약 §6 판정 (b), 목록 정렬 키라
        # 두 시계가 섞이면 안 된다. 포트 `schedule` docstring 이 같은 것을 적는다.
        self.clock = clock

    def execute(
        self,
        store_id: UUID,
        installer_name: str,
        installer_phone: Optional[str],
        scheduled_date: date,
        note: Optional[str],
        hub_ids: list[UUID],
        node_ids: list[UUID],
    ) -> WorkOrderDetailResult:
        """설치 작업서를 세워 저장하고, 그 상세를 채널 밖 모양으로 낸다.

        1. `StoreQueries.exists` 로 매장 존재 확인 — 없으면 STORE_NOT_FOUND
        2. 장치 id dedup — 허브·노드가 둘 다 비면 WORK_ORDER_EMPTY_DEVICES
        3. 소속 검증. 허브는 `HubRepository.find(store_id=…)` 로 **이 매장에서** 찾는다 —
           없으면 HUB_NOT_FOUND. 소속 경계가 조회 술어라 "없는 허브"와 "타 매장 허브"가
           한 답(404)으로 접힌다(cross-tenant 404). 노드는 `NodeRepository.find` 로
           존재를 보고 소속 허브를 다시 **이 매장에서** 찾는다 — 어느 쪽이 없든
           NODE_NOT_FOUND 로 접힌다. 에어컨 페어링 여부는 묻지 않는다 — 페어링 전
           노드도 설치 대상이다.
        4. `WorkOrder.schedule` 로 엔티티를 세운다 — 이름 trim·세 길이 상한·초기 상태·
           `id` 를 그 팩토리가 정한다(판정은 여기 없다)
        5. `WorkOrderRepository.schedule` 로 작업서 + 장치 조인(스냅샷)을 INSERT —
           저장소가 단일 트랜잭션을 보장하고, 상세 투영을 돌려준다
        6. 그 투영을 `WorkOrderDetailResult` 로 옮겨 담는다

        Args:
            store_id: 설치 대상 매장. 존재해야 한다.
            installer_name: 설치 기사 이름. 공백만이면 엔티티가 거절한다.
            installer_phone: 설치 기사 연락처. 안 받았으면 None.
            scheduled_date: 방문 예정일.
            note: 설치 메모. 없으면 None.
            hub_ids: 배정할 허브 id 목록. 중복은 여기서 접는다.
            node_ids: 배정할 노드 id 목록. `hub_ids` 와 함께 비어 있을 수 없다.
        Returns:
            방금 만든 작업서의 상세. 배정 장치가 그대로 `devices` 에 실린다.
        Raises:
            AppException(StoreErrorCode.STORE_NOT_FOUND): 매장이 없을 때.
            AppException(OpsErrorCode.WORK_ORDER_EMPTY_DEVICES): 배정 장치가 하나도 없을 때.
            AppException(DeviceErrorCode.HUB_NOT_FOUND): 허브가 없거나 이 매장 소속이 아닐 때.
            AppException(DeviceErrorCode.NODE_NOT_FOUND): 노드가 없거나, 그 노드의
                소속 허브가 이 매장 것이 아닐 때 — 둘이 한 답으로 접힌다.
            AppException(OpsErrorCode.WORK_ORDER_FIELD_INVALID): 엔티티 팩토리가 이름·
                연락처·메모 상한을 거절할 때(400 — wire 경로의 422 와 다르다).
        """

        # 1 매장이 있는지 본다 — 뒤 장치 검증이 '이 매장 소속' 기준이라 선결 조건이다.
        if not self.store_queries.exists(store_id):
            raise AppException(StoreErrorCode.STORE_NOT_FOUND)

        # 2 장치 id 중복을 순서 보존하며 접고, 둘 다 비면 거절한다.
        hub_ids = list(dict.fromkeys(hub_ids))
        node_ids = list(dict.fromkeys(node_ids))
        if not hub_ids and not node_ids:
            raise AppException(OpsErrorCode.WORK_ORDER_EMPTY_DEVICES)

        # 3 허브·노드가 이 매장 것인지 조회 술어로 확인한다.
        for hub_id in hub_ids:
            if self.hub_repository.find(store_id=store_id, hub_id=hub_id) is None:
                raise AppException(DeviceErrorCode.HUB_NOT_FOUND)

        for node_id in node_ids:
            node = self.node_repository.find(node_id)
            if node is None:
                raise AppException(DeviceErrorCode.NODE_NOT_FOUND)
            # 노드는 store_id 가 없어 소속 허브를 술어로 되물어 역추적한다.
            # 못 찾는 것이 곧 거절이고, 답은 허브 쪽과 같은 404 다 — 아래 §접힘 참조.
            if self.hub_repository.find(store_id=store_id, hub_id=node.hub_id) is None:
                raise AppException(DeviceErrorCode.NODE_NOT_FOUND)

        # 4 엔티티를 세운다 — 이름 trim·세 상한·초기 상태·id 는 팩토리 몫이다.
        order = WorkOrder.schedule(
            store_id=store_id,
            installer_name=installer_name,
            installer_phone=installer_phone,
            scheduled_date=scheduled_date,
            note=note,
            now=self.clock(),
        )

        # 5 작업서와 장치 스냅샷을 한 트랜잭션으로 넣고 상세 투영을 받는다.
        detail = self.work_order_repository.schedule(
            order,
            hub_ids=hub_ids,
            node_ids=node_ids,
        )

        # 6 채널 밖 모양으로 옮겨 담는다.
        return WorkOrderDetailResult.of(detail)
