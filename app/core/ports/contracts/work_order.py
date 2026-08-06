"""ports · View — 설치 작업서(work order) 조회 투영.

작업서 본체와 목록·상세 뷰, 작업서에 배정된 장치 1건을 규정한다. outbound 어댑터가
채워 반환하고 application usecase가 읽어 Result로 옮겨 담는다. 상태 문자열을 담기만
할 뿐 상태전이를 판정하지 않으며, 전이 값 WorkOrderStatus(StrEnum)는
domain.models.ops.enums.work_order_status에 있다.

- 장치 뷰는 스냅샷과 라이브가 섞인다: mac_address/name은 배정 시점 스냅샷이라 장치가
  삭제돼도 남고, node_type/device_status는 조회 시 라이브 조인이라 삭제되면 None이다.
- NOTE 여기 있던 `WorkOrderCloseResultView` 는 2026-08-06 에 지웠다. 저장소가 채우는
  투영이 아니라 usecase가 조립하던 응답 본문이었고(한 이름에 Result 와 View 가 같이
  붙어 있었다), 그 자리는 `application/ops/result/work_order_close_result.py` 다.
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
