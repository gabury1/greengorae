"""ports · View — 설치 작업서(work order) 조회 투영과 종료 트랜잭션 결과 표현.

작업서 본체와 목록·상세 뷰, 작업서에 배정된 장치 1건, complete/cancel 트랜잭션의
결과를 규정한다. outbound 어댑터가 채워 반환하고 application usecase가 읽어 응답·에러
매핑에 쓴다. 상태 문자열을 담기만 할 뿐 상태전이를 판정하지 않으며, 전이 값
WorkOrderStatus(StrEnum)는 domain.models.ops.enums.work_order_status에 있다.

- 장치 뷰는 스냅샷과 라이브가 섞인다: mac_address/name은 배정 시점 스냅샷이라 장치가
  삭제돼도 남고, node_type/device_status는 조회 시 라이브 조인이라 삭제되면 None이다.
- CloseResultView의 outcome은 판정 결과일 뿐이다 — HTTP 404/409로 번역하는 책임은
  application/adapter가 진다.
"""

from datetime import date, datetime
from typing import Literal, Optional
from uuid import UUID

from pydantic import BaseModel


class WorkOrderDeviceView(BaseModel):
    """작업서에 묶인 장치 1개 — 허브 XOR 노드.

    mac_address/name은 배정 시점 스냅샷(장치가 삭제·재배정돼도 이력 유지),
    device_status/node_type은 조회 시 라이브 조인 값(장치가 삭제됐으면 None).
    """

    id: UUID
    hub_id: Optional[UUID] = None
    node_id: Optional[UUID] = None
    device_kind: Literal["HUB", "NODE"]
    mac_address: str
    name: Optional[str] = None
    # 스냅샷 컬럼(mac/name)과 달리 아래 둘은 조회 시점 라이브 조인 —
    # 원본 장치가 삭제됐으면 None으로 떨어져 "이력은 남고 현재상태만 비는" 표현이 된다.
    node_type: Optional[str] = None  # NODE만: SENSOR_NODE | IR_NODE (라이브)
    device_status: Optional[str] = None  # 장치 현재 상태 (라이브, 삭제 시 None)


class WorkOrderView(BaseModel):
    id: UUID
    store_id: UUID
    installer_name: str
    installer_phone: Optional[str] = None
    scheduled_date: date
    status: str = "SCHEDULED"  # 생성 직후 기본 상태
    note: Optional[str] = None
    completed_at: Optional[datetime] = None
    canceled_at: Optional[datetime] = None
    created_at: Optional[datetime] = None


# 아래 둘은 WorkOrderView를 상속해 뷰별로 필드만 얹는다 — 목록엔 집계(device_count),
# 상세엔 실제 장치 리스트. 공통 필드 중복 정의를 피하려는 상속.
class WorkOrderSummaryView(WorkOrderView):
    store_name: str = ""
    device_count: int = 0


class WorkOrderDetailView(WorkOrderView):
    store_name: str = ""
    devices: list[WorkOrderDeviceView] = []


class WorkOrderCloseResultView(BaseModel):
    """complete/cancel 트랜잭션 결과.

    ⚠️ **`outcome` 은 오늘 `"OK"` 만 나간다(2026-08-02).** 실패 두 갈래는 저장소·엔티티가
    도메인 예외로 올린다(`WORK_ORDER_NOT_FOUND` · `WORK_ORDER_ALREADY_CLOSED`).
    구 계약도 응답에 실린 값은 같았다 — 저장소가 그 두 문자열을 돌려주면 유스케이스가
    **그 자리에서** 같은 코드의 예외로 바꿨기 때문이다. 그래도 Literal 을 안 좁히는 것은
    이 모양이 wire 스냅샷(`dashboard_complete_work_order.json` ·
    `dashboard_cancel_work_order.json`)에 얼어 있어서다. 좁히면 wire 계약을 바꾸는 셈이 된다.
    """

    # 순수 표현: 여기선 결과만 담고, 이 outcome을 HTTP 404/409 등으로 번역하는
    # 책임은 application/adapter가 진다(도메인은 판정만, 매핑은 바깥).
    outcome: Literal["OK", "NOT_FOUND", "ALREADY_CLOSED"]
    work_order: Optional[WorkOrderDetailView] = None
    store_status: Optional[str] = None  # complete 후 매장 상태 (cancel은 None)
