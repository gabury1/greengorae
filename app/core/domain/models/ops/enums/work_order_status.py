"""domain · Enum — 작업서 상태.

설치 작업서 한 건이 지금 어느 단계에 있는지를 가르는 어휘. `WorkOrder` 엔티티의 `status`
필드 타입이고, 조회 필터·저장 값도 같은 목록을 쓴다. 이 어휘는 값 목록만 지고 "이 상태에서
저 상태로 갈 수 있나"는 지지 않는다 — 그 판정은 엔티티(`WorkOrder.can_complete` ·
`can_cancel`)가 소유한다.

- 예약(`SCHEDULED`)에서 출발해 완료·취소 중 하나로 간다. 둘 다 종착이고, 되돌아오는
  전이는 엔티티에 없다.
- 저장 제약과 짝이다 — `ck_work_orders_status` 가 같은 세 값을 들고 있다(어댑터
  `persistence/orm/work_order.py`). 값을 더하거나 빼면 두 곳을 함께 고친다.
- 문자열 열거라 값 그대로 어댑터 바인드 파라미터·비교에 쓰인다 — 경계에서 변환이 없다.
"""

from enum import StrEnum


class WorkOrderStatus(StrEnum):
    SCHEDULED = "SCHEDULED"  # 작업서를 세운 직후. 닫을 수 있는 유일한 상태다
    COMPLETED = "COMPLETED"  # 설치를 마쳐 닫았다 — 종착
    CANCELED = "CANCELED"  # 설치가 무산돼 닫았다 — 종착
