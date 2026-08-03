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

    @property
    def can_receive_command(self) -> bool:
        """명령을 받을 수 있는 상태인가.

        `PROVISIONING` 을 포함하는 이유는 갓 붙은 기기가 첫 수신 전까지 그 상태에 머무는데
        **그 사이에도 IR 은 나가기 때문**이다. 여기서 막으면 설치 직후 제어가 안 된다.
        """
        return self in (DeviceStatus.ONLINE, DeviceStatus.PROVISIONING)
