"""domain · Enum — 장비 연결 상태.

허브와 노드가 **보고로 알리는 생사**를 가르는 공용 어휘. `hubs.status`·`nodes.status` 컬럼이
담는 값의 정본이고, 두 장비가 같은 방식으로 살아 있어서(`ReportingDevice`) 어휘도 한 벌이다.

- `PROVISIONING` 연결 전 → `ONLINE` 수신 중 ↔ `OFFLINE` 임계 초과
- 저장 제약과 짝이다 — `ck_hubs_status`·`ck_nodes_status` 가 같은 목록을 들고 있다.
- `OFFLINE` 은 저장값이기도 하고 표시 판정 결과이기도 하다. 마지막 수신이 임계보다
  오래됐으면 저장값이 `ONLINE` 이어도 오프라인으로 **보인다**(`ReportingDevice.judge_status`).
- 에어컨의 `AirconStatus`(가동/비가동/점검)와 분리한다. 계보가 다른 별개 개념이다.
- 문자열 하위형이라 `status == "ONLINE"` 같은 비교·직렬화가 그대로 성립한다.
"""

from enum import StrEnum


class DeviceStatus(StrEnum):
    ONLINE = "ONLINE"  # 수신 중 — 임계 안에 보고가 있었다
    OFFLINE = "OFFLINE"  # 보고가 임계를 넘게 끊겼다
    PROVISIONING = "PROVISIONING"  # 등록됐지만 아직 한 번도 보고하지 않았다

    @property
    def can_receive_command(self) -> bool:
        """명령을 받을 수 있는 상태인가.

        `PROVISIONING` 을 포함하는 이유는 갓 붙은 기기가 첫 수신 전까지 그 상태에 머무는데
        **그 사이에도 IR 은 나가기 때문**이다. 여기서 막으면 설치 직후 제어가 안 된다.
        """
        return self in (DeviceStatus.ONLINE, DeviceStatus.PROVISIONING)
