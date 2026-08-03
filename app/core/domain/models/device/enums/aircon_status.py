"""에어컨 상태 enum.

협력자: 순수 데이터 값객체와 그에 붙은 도메인 규칙. Application 유스케이스·Outbound 어댑터(리포지토리)와
        인바운드 어댑터(MQTT 수신)가 이 타입을 생성·조회·전달하는 공용 계약으로 소비한다. 방향은 항상 바깥→안.
"""

from enum import StrEnum


class AirconStatus(StrEnum):
    """에어컨 상태 값객체. 값은 DB CHECK(ck_aircons_status)와 1:1. 허브·노드의
    ONLINE/OFFLINE 계보와 어휘가 다른 별개 개념(가동/비가동/점검)이라 분리한다.
    """

    ACTIVE = "ACTIVE"
    INACTIVE = "INACTIVE"
    MAINTENANCE = "MAINTENANCE"

    @property
    def is_operable(self) -> bool:
        """가동할 수 있는 상태인가 — 명령을 보내도 되는지의 첫 관문이다.

        규칙을 값이 지는 이유는 **엔티티를 못 세우는 자리가 있기 때문**이다. 조인 투영은
        상태 문자열만 실어 오므로 `Aircon.is_operable()` 을 부를 수 없고, 그러면 그 자리마다
        `== "ACTIVE"` 리터럴이 하나씩 늘어난다(2026-08-04 에 실제로 늘렸다가 되돌렸다).
        """
        return self is AirconStatus.ACTIVE
