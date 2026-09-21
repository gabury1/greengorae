"""domain · Service — 스스로 보고해 온 기기의 배치 줄(`hubs`/`nodes`)을 존재 보장한다."""

import logging
from datetime import datetime

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device.enums.device_type import DeviceType
from app.core.domain.models.device.enums.node_type import NodeType
from app.core.domain.models.device.hub import Hub
from app.core.domain.models.device.node import Node
from app.core.domain.services.device.registry_gate_service import RegistryGateService
from app.core.ports.repositories.hub_repository import HubRepository
from app.core.ports.repositories.node_repository import NodeRepository

logger = logging.getLogger(__name__)


class DeviceAssignmentService:
    def __init__(
        self,
        hub_repository: HubRepository,
        node_repository: NodeRepository,
        registry_gate: RegistryGateService,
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
                (`RegistryGateService.require_in_registry`).
        """
        self.registry_gate.require_in_registry(mac_address, expected=DeviceType.HUB, role="hub")
        return self.hub_repository.announce(Hub.provision(mac_address=mac_address, now=now))

    def upsert_node(self, hub_mac: str, node_mac: str, node_type: str, *, now: datetime) -> Node:
        """상위 허브 밑에 노드를 존재 보장한다. **대장에 있는 물건만이다.**

        게이트가 허브 조회보다 앞에 선다 — 모르는 물건은 어느 허브 밑인지 따지기 전에
        돌려보낸다. 상위 허브 쪽 MAC 은 여기서 다시 안 잰다: `hubs` 에 줄이 있다는 것이
        곧 그 MAC 이 게이트를 지났다는 뜻이고(배치 줄을 만드는 길이 `upsert_hub` 뿐이다),
        한 번 더 조회하면 리포트 한 건에 대장 조회가 두 번 난다.

        **`announce` 가 `None` 을 돌려주면 소속을 못 채운 것이다** — 이미 다른 허브가
        주인이거나, 사람이 떼어 무소속(`hub_id IS NULL`)이라 소속이 사람의 배치로만
        생겨야 하기 때문이다. 그 사실을 `NODE_HUB_MISMATCH` 로 올리고 원인을 갈라
        로그에 남긴다. 이 예외는 `ReportService.process_report` 의 넓은
        `except Exception` 이 삼키므로 MQTT 수신 루프는 안 죽는다 — 다만 그 리포트의
        리딩은 저장되지 않는다(기존 게이트 거부와 같은 대가).

        Raises:
            AppException: 노드 MAC 이 대장에 없거나 폐기됐거나 **대장이 적은 종류와 다르면**
                게이트 거부(`RegistryGateService.require_in_registry`). 상위 허브가 없으면
                HUB_NOT_FOUND. 소속을 못 채우면(다른 허브 소유 또는 무소속) NODE_HUB_MISMATCH.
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
        """보고가 소속을 못 바꿨다 — 원인을 갈라 관측 가능하게 남긴다.

        원인은 둘이다 — **다른 허브가 이미 주인**(현장 배선 문제: 같은 MAC 을 두
        허브가 물었거나, 옛 허브 밑 노드를 새 허브로 착각하고 꽂았다)이거나, **사람이
        허브에서 뗀 뒤라 무소속**(`hub_id IS NULL` — 소속은 사람의 배치로만 다시
        생긴다)이다. 현재 소속을 다시 읽어 어느 쪽인지 갈라 적는다. `log_group` 이
        `telemetry` 인 이유: 보안 위협이 아니라 배선·운영 신호다 — 거부 자체는
        `RegistryGateService` 의 `device_announce_rejected`(`log_group=security`)와 다른
        결이라 섞지 않는다.
        """
        current = self.node_repository.find_by(mac_address=node_mac)
        if current is not None and current.hub_id is None:
            event = "node_report_unassigned"
            message = "무소속 노드가 재보고했다 — 소속은 사람의 배치로만 생긴다"
        else:
            event = "node_report_hub_mismatch"
            message = "다른 허브가 이미 주인인 노드가 재보고했다 — 소속을 안 바꿨다"
        logger.info(
            message,
            extra={
                "_obs": {
                    "event": event,
                    "log_group": "telemetry",
                    "payload": {"mac_address": node_mac, "reporting_hub_mac": hub_mac},
                }
            },
        )
