"""domain · Service — 스스로 보고해 온 기기의 배치 줄(`hubs`/`nodes`)을 존재 보장한다.

허브·노드가 최초 접속하거나 재보고할 때 그 레코드를 존재 보장(upsert)한다. 이 판정은 기기를
아직 세우기 전이라 붙일 인스턴스가 없고, 노드 쪽은 **상위 허브라는 다른 엔티티**를 봐야
답이 나오므로 어느 한 엔티티에도 담기지 않는다.

NOTE **이름을 내주고 자리를 옮겼다.** 이 서비스는 기기 대장이 아니라 배치(소속)를 만든다 —
`register`(대장 등록) / `assign`(배치·매장 할당) 을 가르면서 전 이름을 내주고
`DeviceAssignmentService` 가 됐다. 그 이름은 **이미 새 주인이 있다** — 사람이 물건을 대장에
올리는 `DeviceRegistrationService`. 이 자리에 대장 어휘를 다시 들이지 마라.

- upsert_hub: MAC 하나로 멱등 생성/갱신. 이름·펌웨어·상태·id 는 `Hub.provision` 이 정한다.
- upsert_node: 상위 허브가 없으면 HUB_NOT_FOUND 로 거부한다 — 소속 없는 고아 노드를 막는다.
- **대장 게이트가 두 슬롯 앞에 선다** — 아래 문단.
- 부작용: 두 저장소 포트로 행을 만들거나 last_seen 을 밀어 올린다. 되돌리지 않는다.

## `announce` 게이트가 여기 사는 이유

**이 서비스가 `announce` 의 유일한 호출자다.** 그래서 저장소의 `announce` SQL 을 안 고치고
여기 한 자리에서 막는다 — 원자 upsert 안에 판정을 넣으면 "존재 보장"이라는 그 슬롯의 뜻이
흐려지고, 같은 판정이 허브·노드 두 어댑터로 갈린다.

**FK 위반보다 앞에 선다.** `hubs.mac_address`·`nodes.mac_address` 는 이미 대장을 참조하므로
등록 안 된 MAC 은 INSERT 단계에서도 어차피 막히지만, 그건 번역 없는 `IntegrityError`(500)라
*무엇이 왜 거부됐는지*가 안 남는다. 조회 단계에서 걸러 도메인 에러로 말한다.

**폐기(`retired_at`)도 거부한다.** 존재만 보면 폐기한 기기를 다시 꽂았을 때 조용히
살아난다(설계 결정 Q3). 판정은 `is_retired_state` 하나로 모은다.

**종류 일치도 거부한다.** 저장 제약의 축이 둘이라(존재 + 종류) 한쪽만 서면 나머지 축의 거절이
그대로 무번역 `IntegrityError` 가 된다 — 위 문단이 없애려던 실패 모양 그대로다. 게다가 그
예외는 유일한 호출부가 삼키므로 거부 로그조차 안 남는다.

NOTE **게이트 자체는 2026-09-21 에 자리를 옮겼다.** 판정 로직(대장 부재·폐기·종류 불일치)은
더 이상 이 클래스의 메서드가 아니라 `RegistryGate` 도메인 서비스다 — 사람이 노드를 허브에
배치하는 창구(`NodePlacementService.attach`)가 **같은 판정**을 묻기 시작해서다(허브
화이트리스트 설계 §3 D9). 두 창구가 판정을 각자 다시 쓰면 한쪽만 자란다는 것이 이 서비스가
이미 한 번 겪은 사고였다 — 그래서 이번에는 판정을 공유 인스턴스로 뽑아 양쪽 생성자에
주입하고, 이 서비스는 그 인스턴스를 부르는 얇은 위임으로 남는다.

**`upsert_node` 는 `announce` 의 `None` 도 번역한다(§3 D8, 2단계).** 저장소가 다른 허브가
이미 주인인 MAC 의 재보고를 조용히 무시하고 `None` 을 돌려주면, 그 사실을 도메인 예외로
올린다 — 그러지 않으면 `ReportService.process_report` 가 `node=None` 인 채로 그냥 지나가
"등록 실패"와 "소속 충돌"을 구분 못 하고 리딩만 조용히 버린다.

주요 협력자
- `HubRepository` / `NodeRepository`(포트): 존재 보장 슬롯(`announce`)과 허브 조회.
- `RegistryGate`(도메인 서비스): 대장 게이트 판정의 정본. 허브 배정과 노드 배정 둘의 유일한
  게이트 호출부다. 이 서비스는 대장을 **읽기만** 한다(쓰기는 사람의 창구인 등록 유즈케이스
  몫이다) — 그 읽기 슬롯도 `RegistryGate` 안에 있다.
- `Hub` / `Node`(엔티티): 값 규칙과 초기 상태의 정본(`provision`). 반환 타입이기도 하다.
"""

import logging
from datetime import datetime

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device.enums.device_type import DeviceType
from app.core.domain.models.device.enums.node_type import NodeType
from app.core.domain.models.device.hub import Hub
from app.core.domain.models.device.node import Node
from app.core.domain.services.device.registry_gate import RegistryGate
from app.core.ports.repositories.hub_repository import HubRepository
from app.core.ports.repositories.node_repository import NodeRepository

logger = logging.getLogger(__name__)


class DeviceAssignmentService:
    def __init__(
        self,
        hub_repository: HubRepository,
        node_repository: NodeRepository,
        registry_gate: RegistryGate,
    ):
        self.hub_repository = hub_repository
        self.node_repository = node_repository
        self.registry_gate = registry_gate

    def upsert_hub(self, mac_address: str, *, now: datetime) -> Hub:
        """최초 접속한 허브를 존재 보장한다. **대장에 있는 물건만이다.**

        **이름·펌웨어·상태·id 를 여기서 짓지 않는다** — `Hub.provision` 이 정본이다.
        같은 규칙을 여기서 한 번 더 지으면 두 벌이 되고, 두 벌이면 한쪽만 자란다.

        Raises:
            AppException: 대장에 없으면 DEVICE_NOT_REGISTERED, 폐기됐으면 DEVICE_RETIRED,
                대장이 적은 종류가 허브가 아니면 DEVICE_TYPE_MISMATCH
                (`RegistryGate.require_in_registry`).
        """
        self.registry_gate.require_in_registry(mac_address, expected=DeviceType.HUB, role="hub")
        return self.hub_repository.announce(Hub.provision(mac_address=mac_address, now=now))

    def upsert_node(self, hub_mac: str, node_mac: str, node_type: str, *, now: datetime) -> Node:
        """상위 허브 밑에 노드를 존재 보장한다. **대장에 있는 물건만이다.**

        게이트가 허브 조회보다 앞에 선다 — 모르는 물건은 어느 허브 밑인지 따지기 전에
        돌려보낸다. 상위 허브 쪽 MAC 은 여기서 다시 안 잰다: `hubs` 에 줄이 있다는 것이
        곧 그 MAC 이 게이트를 지났다는 뜻이고(배치 줄을 만드는 길이 `upsert_hub` 뿐이다),
        한 번 더 조회하면 리포트 한 건에 대장 조회가 두 번 난다.

        **`announce` 가 `None` 을 돌려주면 소속 충돌이다**(§3 D8) — 이미 다른 허브가 그
        MAC 의 주인이라 저장소가 아무것도 안 바꿨다는 뜻이다. 그 사실을
        `NODE_HUB_MISMATCH` 로 올리고 `node_report_hub_mismatch` 로 남긴다. 이 예외는
        `ReportService.process_report` 의 넓은 `except Exception` 이 삼키므로 MQTT 수신
        루프는 안 죽는다 — 다만 그 리포트의 리딩은 저장되지 않는다(기존 게이트 거부와
        같은 대가).

        Raises:
            AppException: 노드 MAC 이 대장에 없거나 폐기됐거나 **대장이 적은 종류와 다르면**
                게이트 거부(`RegistryGate.require_in_registry`). 상위 허브가 없으면
                HUB_NOT_FOUND. 다른 허브가 이미 그 MAC 의 주인이면 NODE_HUB_MISMATCH.
            ValueError: `node_type` 이 `NodeType` 밖의 어휘면. 게이트가 종류를 재려면 그
                어휘를 먼저 접어야 해서 `Node.provision` 보다 앞에서 걸린다 — 던지는 예외는
                같다.
        """
        # 좁은 어휘로 접어 넓은 어휘로 올린다. 값이 같아 항등이고(`test_device_type.py` 가
        # 값마다 잰다), 그 항등 덕에 매핑표 없이 게이트가 대장과 같은 축으로 비교할 수 있다.
        announced = DeviceType(NodeType(node_type).value)
        self.registry_gate.require_in_registry(node_mac, expected=announced, role="node")
        hub = self.hub_repository.find_by(mac_address=hub_mac)
        # WHY: 상위 허브가 없는 노드는 소속이 없는 고아가 되므로 등록 자체를 거부한다.
        if hub is None:
            raise AppException(DeviceErrorCode.HUB_NOT_FOUND)
        # `Node.provision` 이 `NodeType(node_type)` 으로 어휘를 거른다 — 여기서 안 거르면
        # 펌웨어가 보낸 원시 문자열이 그대로 SQL 까지 가 CHECK 위반으로 터진다
        # (포트 Raises 참조).
        node = self.node_repository.announce(
            Node.provision(hub_id=hub.id, mac_address=node_mac, node_type=node_type, now=now)
        )
        if node is None:
            self._log_hub_mismatch(node_mac=node_mac, hub_mac=hub_mac)
            raise AppException(DeviceErrorCode.NODE_HUB_MISMATCH)
        return node

    def _log_hub_mismatch(self, *, node_mac: str, hub_mac: str) -> None:
        """다른 허브가 이미 주인인 MAC 이 재보고했다 — 관측 가능하게 남긴다.

        `log_group` 이 `telemetry` 인 이유(허브 화이트리스트 설계 §8.4): 이것은 보안 위협이
        아니라 **현장 배선 문제**(같은 MAC 을 두 허브가 물었거나, 아직 옛 허브 밑에 있는
        노드를 새 허브로 착각하고 꽂았다)의 신호다. 거부 자체는 `RegistryGate` 의
        `device_announce_rejected`(`log_group=security`)와 다른 결이라 섞지 않는다.
        """
        logger.info(
            "다른 허브가 이미 주인인 노드가 재보고했다 — 소속을 안 바꿨다",
            extra={
                "_obs": {
                    "event": "node_report_hub_mismatch",
                    "log_group": "telemetry",
                    "payload": {"mac_address": node_mac, "reporting_hub_mac": hub_mac},
                }
            },
        )
