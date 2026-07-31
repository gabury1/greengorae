"""설치 작업서(work order) 생성 유스케이스.

목적: 설치 SOP 2단계 말미에 매장/허브/노드 매핑 스냅샷을 담은 작업서를 만든다.
핵심 책임: 매장 존재 → 장치 dedup → 허브·노드가 해당 매장 소속인지 검증 →
  작업서+장치 조인 INSERT까지의 순서를 조율(검증 실패 시 도메인 에러코드로 중단).
주요 협력자:
  - HubRepository/NodeRepository (포트): 허브·노드 조회로 유효성 검증
  - StoreRepository (포트): 매장 존재 확인
  - WorkOrderRepository (포트): 작업서+장치 스냅샷을 단일 트랜잭션으로 생성
  - WorkOrderDetailView (도메인 모델): 생성 결과 반환 타입
  - AppException/OpsErrorCode/DeviceErrorCode/StoreErrorCode (공통): 검증 실패를 계약된 에러로 표현
"""

from datetime import date
from typing import Optional
from uuid import UUID

from app.common.error import AppException, DeviceErrorCode, OpsErrorCode, StoreErrorCode
from app.core.ports.contracts.work_order import WorkOrderDetailView
from app.core.ports.repositories.hub_repository import HubRepository
from app.core.ports.repositories.node_repository import NodeRepository
from app.core.ports.repositories.store_repository import StoreRepository
from app.core.ports.repositories.work_order_repository import WorkOrderRepository


class CreateWorkOrderUsecase:
    """설치 작업서 생성 (설치 SOP 2단계 말미 — 장치 매핑 직후).

    실행 흐름:
        1. 매장 존재 확인 — 없으면 STORE_NOT_FOUND
        2. 장치 id dedup — 둘 다 비면 WORK_ORDER_EMPTY_DEVICES
        3. 허브: **이 매장에서** 찾는다 — 없으면 HUB_NOT_FOUND. 소속 경계가 조회 술어라
           "없는 허브"와 "타 매장 허브"가 한 답(404)으로 접힌다(cross-tenant 404).
           노드: 존재(NODE_NOT_FOUND) + 소속 허브를 **이 매장에서** 찾는다
           (못 찾으면 WORK_ORDER_DEVICE_NOT_IN_STORE).
           에어컨 페어링 여부는 묻지 않는다 — 페어링 전 노드도 설치 대상.
        4. 작업서 + 장치 조인(스냅샷) INSERT — repo가 단일 트랜잭션 보장
    """

    def __init__(
        self,
        work_order_repository: WorkOrderRepository,
        hub_repository: HubRepository,
        node_repository: NodeRepository,
        store_repository: StoreRepository,
    ):
        self._work_orders = work_order_repository
        self._hubs = hub_repository
        self._nodes = node_repository
        self._stores = store_repository

    def execute(
        self,
        store_id: UUID,
        installer_name: str,
        installer_phone: Optional[str],
        scheduled_date: date,
        note: Optional[str],
        hub_ids: list[UUID],
        node_ids: list[UUID],
    ) -> WorkOrderDetailView:
        # 매장 먼저 확인 — 뒤 장치 검증이 '해당 매장 소속' 기준이므로 매장이 선결 조건.
        if not self._stores.store_exists(store_id):
            raise AppException(StoreErrorCode.STORE_NOT_FOUND)

        # dict.fromkeys: 입력 순서를 보존하면서 중복 id 제거(같은 장치 두 번 매핑 방지).
        hub_ids = list(dict.fromkeys(hub_ids))
        node_ids = list(dict.fromkeys(node_ids))
        # 허브·노드 둘 다 비면 매핑할 장치가 없는 빈 작업서 — 무의미하므로 거부.
        if not hub_ids and not node_ids:
            raise AppException(OpsErrorCode.WORK_ORDER_EMPTY_DEVICES)

        # 매장 경계는 술어로 친다 — 무경계로 읽고 파이썬에서 비교하지 않는다.
        # 전에는 `find_hub_by_id(hub_id)` 로 읽어 `hub.store_id != store_id` 를 비교했다.
        # 그 형태의 값은 셋이다: ① 비교를 빠뜨리면 조용히 통과한다(여기선 호출 자체가 안 된다),
        # ② 남의 매장 허브가 프로세스에 들어온다(로그·타이밍으로 샌다),
        # ③ 읽기와 쓰기 사이에 소속이 바뀌면 판정이 낡는다(한 문장이면 낄 틈이 없다).
        for hub_id in hub_ids:
            hub = self._hubs.find_hub(store_id, hub_id)
            # 못 찾는 것이 곧 거절이다 — "없는 허브"와 "타 매장 허브"가 여기서 한 답으로
            # 접힌다. 그게 이 판의 목적이다(cross-tenant 는 404 로 나간다).
            if hub is None:
                raise AppException(DeviceErrorCode.HUB_NOT_FOUND)

        for node_id in node_ids:
            node = self._nodes.find_node(node_id)
            if node is None:
                raise AppException(DeviceErrorCode.NODE_NOT_FOUND)
            # 노드는 자체 store_id가 없어 소속 허브를 통해 매장 소속을 역추적한다.
            # 알아낸 hub_id 를 **다음 질문의 술어로** 쓴다 — "이 매장에서 저 허브를 찾아봐".
            # 못 찾으면 그게 답이다(전에도 `hub is None` 은 같은 코드로 떨어졌다).
            if self._hubs.find_hub(store_id, node.hub_id) is None:
                raise AppException(OpsErrorCode.WORK_ORDER_DEVICE_NOT_IN_STORE)

        # 검증 통과분만 넘겨 repo가 작업서+장치 조인을 단일 트랜잭션으로 커밋.
        return self._work_orders.create_work_order(
            store_id=store_id,
            installer_name=installer_name,
            installer_phone=installer_phone,
            scheduled_date=scheduled_date,
            note=note,
            hub_ids=hub_ids,
            node_ids=node_ids,
        )
