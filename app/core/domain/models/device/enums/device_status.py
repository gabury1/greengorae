"""허브·노드 공용 상태 enum.

협력자: 순수 데이터 값객체와 그에 붙은 도메인 규칙. Application 유스케이스·Outbound 어댑터(리포지토리)와
        인바운드 어댑터(MQTT 수신)가 이 타입을 생성·조회·전달하는 공용 계약으로 소비한다. 방향은 항상 바깥→안.
"""

from enum import StrEnum


class DeviceStatus(StrEnum):
    """허브·노드 공용 상태 값객체. 값은 DB CHECK(ck_hubs_status·ck_nodes_status)와 1:1.
    PROVISIONING(연결 전) → ONLINE(수신 중) ↔ OFFLINE(임계 초과). str 하위형이라
    `status == "ONLINE"` 같은 기존 비교·직렬화가 무변경으로 성립한다.
    """

    ONLINE = "ONLINE"
    OFFLINE = "OFFLINE"
    PROVISIONING = "PROVISIONING"
