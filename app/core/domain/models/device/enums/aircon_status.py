"""domain · Enum — 에어컨 상태."""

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
