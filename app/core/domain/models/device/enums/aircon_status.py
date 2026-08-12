"""domain · Enum — 에어컨 상태.

에어컨 한 대가 지금 가동 대상인지를 가르는 어휘. `aircons.status` 컬럼이 담는 값의 정본이고,
"명령을 보내도 되나"의 첫 관문인 `is_operable` 이 여기 붙는다.

- `ACTIVE` 가동 중 — 명령을 받는다 / `INACTIVE` 철거·비가동 / `MAINTENANCE` 점검 중
- 저장 제약과 짝이다 — `ck_aircons_status` 가 같은 목록을 들고 있다.
- 허브·노드의 `DeviceStatus`(ONLINE/OFFLINE)와 분리한다. 계보가 다른 별개 개념이라
  합치면 한쪽 값이 다른 쪽에 새어 든다.
"""

from enum import StrEnum


class AirconStatus(StrEnum):
    ACTIVE = "ACTIVE"  # 가동 중 — 명령을 받는다
    INACTIVE = "INACTIVE"  # 철거·비가동
    MAINTENANCE = "MAINTENANCE"  # 점검 중

    @property
    def is_operable(self) -> bool:
        """가동할 수 있는 상태인가 — 명령을 보내도 되는지의 첫 관문이다.

        규칙을 값이 지는 이유는 **엔티티를 못 세우는 자리가 있기 때문**이다. 조인 투영은
        상태 문자열만 실어 오므로 `Aircon.is_operable()` 을 부를 수 없고, 그러면 그 자리마다
        `== "ACTIVE"` 리터럴이 하나씩 늘어난다.
        """
        return self is AirconStatus.ACTIVE
