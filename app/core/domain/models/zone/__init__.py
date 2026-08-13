"""zone 도메인 배럴.

NOTE **전역 `models/__init__.py` 에는 안 올린다.** device 도메인이 그렇게 했고 같은 근거다 —
그 파일은 평면 시절의 집약 목록이라 도메인 폴더를 하나 열 때마다 늘려야 할 이유가 없고,
늘리면 도메인 하나를 읽으려는 import 가 다른 도메인 전부를 끌고 온다.
"""

from app.core.domain.models.zone.enums.zone_status import ZoneStatus
from app.core.domain.models.zone.zone import Zone

__all__ = [
    "Zone",
    "ZoneStatus",
]
