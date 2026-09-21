"""zone 도메인 배럴.

NOTE **전역 `models/__init__.py` 에는 안 올린다.** 그 파일은 평면 시절의 집약 목록이라 도메인
폴더를 하나 열 때마다 늘려야 할 이유가 없고, 늘리면 도메인 하나를 읽으려는 import 가 다른
도메인 전부를 끌고 온다.

선례는 device 가 아니다 — 그쪽은 `Aircon`·`Hub`·`Node`·`DeviceCommand` 가 전역 배럴에
**올라가 있다**(`Device`·`ReportingDevice` 만 빠져 있어 그 갈래는 반쯤 올라간 상태다).
한 낱도 안 올린 도메인은 `ops` 하나이고(`WorkOrder`), 그 뒤로 새로 연 도메인 폴더는 그 모양을
따른다. 즉 저 목록은 규약이 아니라 남은 부채다 — 여기가 그것을 늘리지 않는 자리다.

NOTE `RuleAction`·`RuleComparison`·`ScheduleKind` 는 `zone/enums/__init__.py`(어휘
배럴)에는 있지만 여기(엔티티 배럴)에는 **일부러 안 올린다.** 아래 `__all__` 의 어휘
넷(`OperationMode`·`ScheduleChangeCause`·`ScheduleChangeKind`·`ZoneStatus`)은 이 파일이
"늘리지 않는 자리" 라고 선언(`f57cf72`)하기 **전부터** 올라 있던 부채다 — 그 뒤로 생긴
`ScheduleKind`(`3e2df93`) · `RuleAction`·`RuleComparison`(`c6f5b9a`)은 그 선언을 따라
안 올렸다. 이 배럴을 실제로 `from ... import` 하는 자리가 코드베이스 어디에도 없다
(2026-09-21 확인) — 전부 각 모듈 경로로 직접 import 한다.
"""

from app.core.domain.models.zone.enums.operation_mode import OperationMode
from app.core.domain.models.zone.enums.schedule_change_cause import ScheduleChangeCause
from app.core.domain.models.zone.enums.schedule_change_kind import ScheduleChangeKind
from app.core.domain.models.zone.enums.zone_status import ZoneStatus
from app.core.domain.models.zone.operation_mode import ZoneOperationMode
from app.core.domain.models.zone.schedule import ZoneSchedule
from app.core.domain.models.zone.schedule_change import ZoneScheduleChange
from app.core.domain.models.zone.zone import Zone

__all__ = [
    "OperationMode",
    "ScheduleChangeCause",
    "ScheduleChangeKind",
    "Zone",
    "ZoneOperationMode",
    "ZoneSchedule",
    "ZoneScheduleChange",
    "ZoneStatus",
]
