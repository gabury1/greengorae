# ══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Domain · Model   [폴더: domain/models]
# 왜 이 레이어인가: 작업서(설치 오더)와 그에 묶인 장치·요약·상세·마감결과를
#   순수 데이터 구조로 '정의'만 한다. DB/HTTP/MQTT 호출도, 비즈니스 판정 로직도
#   없다 — 조회·트랜잭션의 결과를 담아 나르는 엔티티/값객체의 핵이다.
#   WorkOrderCloseResult.outcome처럼 상태를 '표현'만 하고, 그걸 에러로 매핑하는
#   판단은 바깥(usecase)이 한다.
# 의존 규칙: domain은 아무것도(어댑터·application·인프라) import하지 않는다.
# 경계 점검: ✅ import는 stdlib(datetime/typing/uuid)와 pydantic BaseModel뿐 —
#   DB/네트워크/프레임워크 어댑터 참조 0, I/O 0. pydantic은 순수 데이터 검증
#   용도(값객체 도구)로만 쓰여 인프라 결합이 아니므로 도메인 순수성 유지.
# ═══════════════════════════════════════════════════════
"""작업서(설치 오더) 도메인 모델.

목적: 매장 장치 설치/철거 작업서와 그 부속 데이터를 표현하는 순수 값객체 묶음.
핵심 책임:
  - WorkOrder / WorkOrderSummary / WorkOrderDetail: 작업서 본체와 목록·상세 뷰.
  - WorkOrderDevice: 작업서에 배정된 허브 또는 노드 1개(스냅샷+라이브 혼합).
  - WorkOrderCloseResult: complete/cancel 트랜잭션의 결과 표현.
협력자: 이 모델들은 outbound 어댑터(레포지토리)가 채워서 반환하고,
  application usecase가 읽어 응답·에러 매핑에 쓴다. 이 파일 자체는 그들을 모른다.
"""

from datetime import date, datetime
from typing import Literal, Optional
from uuid import UUID

from pydantic import BaseModel


class WorkOrderDevice(BaseModel):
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


class WorkOrder(BaseModel):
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


# 아래 둘은 WorkOrder를 상속해 뷰별로 필드만 얹는다 — 목록엔 집계(device_count),
# 상세엔 실제 장치 리스트. 공통 필드 중복 정의를 피하려는 상속.
class WorkOrderSummary(WorkOrder):
    store_name: str = ""
    device_count: int = 0


class WorkOrderDetail(WorkOrder):
    store_name: str = ""
    devices: list[WorkOrderDevice] = []


class WorkOrderCloseResult(BaseModel):
    """complete/cancel 트랜잭션 결과 — outcome으로 usecase가 에러를 매핑한다."""

    # 순수 표현: 여기선 결과만 담고, 이 outcome을 HTTP 404/409 등으로 번역하는
    # 책임은 application/adapter가 진다(도메인은 판정만, 매핑은 바깥).
    outcome: Literal["OK", "NOT_FOUND", "ALREADY_CLOSED"]
    work_order: Optional[WorkOrderDetail] = None
    store_status: Optional[str] = None  # complete 후 매장 상태 (cancel은 None)
