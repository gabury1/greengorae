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
