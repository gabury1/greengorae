# ══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case   [폴더: application/ops]
# 왜 이 레이어인가: 설치 작업서 생성이라는 하나의 유스케이스를 조율한다.
#   장치 저장소·작업서 저장소(둘 다 포트)를 순서대로 호출해 매장/허브/노드
#   유효성을 검증하고 마지막에 작업서를 INSERT한다. 자기 비즈니스 규칙(판정)은
#   두지 않고 흐름과 검증 순서만 지휘하며, DB·HTTP 직접 접근은 전부 포트에 위임한다.
# 의존 규칙: application → ports·domain 만. adapters·fastapi·sqlalchemy 직접 import 금지.
# 경계 점검: ✅ import는 common.error(크로스커팅), domain.models.work_order,
#   ports.device_repository, ports.work_order_repository 뿐 — 모든 I/O가 포트 인터페이스
#   경유(self._devices / self._work_orders)이고 구체 어댑터·ORM·프레임워크 참조 0. 방향 준수.
# ═══════════════════════════════════════════════════════
"""설치 작업서(work order) 생성 유스케이스.

목적: 설치 SOP 2단계 말미에 매장/허브/노드 매핑 스냅샷을 담은 작업서를 만든다.
핵심 책임: 매장 존재 → 장치 dedup → 허브·노드가 해당 매장 소속인지 검증 →
  작업서+장치 조인 INSERT까지의 순서를 조율(검증 실패 시 도메인 에러코드로 중단).
주요 협력자:
  - DeviceRepository (포트): 매장 존재·허브·노드 조회로 유효성 검증
  - WorkOrderRepository (포트): 작업서+장치 스냅샷을 단일 트랜잭션으로 생성
  - WorkOrderDetail (도메인 모델): 생성 결과 반환 타입
  - AppException/DashboardErrorCode (공통): 검증 실패를 계약된 에러로 표현
"""

from datetime import date
from typing import Optional
from uuid import UUID

from app.common.error import AppException, DashboardErrorCode
from app.core.domain.models.work_order import WorkOrderDetail
from app.core.ports.device_repository import DeviceRepository
from app.core.ports.work_order_repository import WorkOrderRepository


class CreateWorkOrderUsecase:
    """설치 작업서 생성 (설치 SOP 2단계 말미 — 장치 매핑 직후).

    실행 흐름:
        1. 매장 존재 확인 — 없으면 STORE_NOT_FOUND
        2. 장치 id dedup — 둘 다 비면 WORK_ORDER_EMPTY_DEVICES
        3. 허브: 존재(HUB_NOT_FOUND) + 해당 매장 소속(WORK_ORDER_DEVICE_NOT_IN_STORE)
           노드: 존재(NODE_NOT_FOUND) + 소속 허브가 해당 매장 소속.
           에어컨 페어링 여부는 묻지 않는다 — 페어링 전 노드도 설치 대상.
        4. 작업서 + 장치 조인(스냅샷) INSERT — repo가 단일 트랜잭션 보장
    """

    def __init__(self, work_order_repo: WorkOrderRepository, device_repo: DeviceRepository):
        self._work_orders = work_order_repo
        self._devices = device_repo

    def execute(
        self,
        store_id: UUID,
        installer_name: str,
        installer_phone: Optional[str],
        scheduled_date: date,
        note: Optional[str],
        hub_ids: list[UUID],
        node_ids: list[UUID],
    ) -> WorkOrderDetail:
        # 매장 먼저 확인 — 뒤 장치 검증이 '해당 매장 소속' 기준이므로 매장이 선결 조건.
        if not self._devices.store_exists(store_id):
            raise AppException(DashboardErrorCode.STORE_NOT_FOUND)

        # dict.fromkeys: 입력 순서를 보존하면서 중복 id 제거(같은 장치 두 번 매핑 방지).
        hub_ids = list(dict.fromkeys(hub_ids))
        node_ids = list(dict.fromkeys(node_ids))
        # 허브·노드 둘 다 비면 매핑할 장치가 없는 빈 작업서 — 무의미하므로 거부.
        if not hub_ids and not node_ids:
            raise AppException(DashboardErrorCode.WORK_ORDER_EMPTY_DEVICES)

        for hub_id in hub_ids:
            hub = self._devices.find_hub_by_id(hub_id)
            if hub is None:
                raise AppException(DashboardErrorCode.HUB_NOT_FOUND)
            # 타 매장 허브를 이 매장 작업서에 끌어오는 것 차단(소속 경계 강제).
            if hub.store_id != store_id:
                raise AppException(DashboardErrorCode.WORK_ORDER_DEVICE_NOT_IN_STORE)

        for node_id in node_ids:
            node = self._devices.find_node(node_id)
            if node is None:
                raise AppException(DashboardErrorCode.NODE_NOT_FOUND)
            # 노드는 자체 store_id가 없어 소속 허브를 통해 매장 소속을 역추적한다.
            hub = self._devices.find_hub_by_id(node.hub_id)
            if hub is None or hub.store_id != store_id:
                raise AppException(DashboardErrorCode.WORK_ORDER_DEVICE_NOT_IN_STORE)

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
