"""작업서(설치 오더) 도메인 모델.

목적: 매장 장치 설치/철거 작업서의 상태전이 값을 표현한다.
핵심 책임:
  - WorkOrderStatus: 작업서 상태전이 값(SCHEDULED/COMPLETED/CANCELED).
협력자: 어댑터의 상태 필터·바인드 파라미터와 application usecase의 입력 계약.
  조회 결과 read model(WorkOrderView 등)은 ports/read_models/work_order.py에 있다.
"""

from enum import StrEnum


class WorkOrderStatus(StrEnum):
    """작업서 상태전이 값. DB ck_work_orders_status(SCHEDULED/COMPLETED/CANCELED)와 동일.

    StrEnum이라 str과 호환 — 어댑터 바인드 파라미터·비교에 값 그대로 쓰인다.
    """

    SCHEDULED = "SCHEDULED"
    COMPLETED = "COMPLETED"
    CANCELED = "CANCELED"
