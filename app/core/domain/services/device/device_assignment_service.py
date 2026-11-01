"""domain · Service — 스스로 보고해 온 기기의 배치 줄(`hubs`/`nodes`)을 존재 보장한다."""

import logging
from dataclasses import dataclass
from datetime import datetime

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device.enums.device_type import DeviceType
from app.core.domain.models.device.enums.node_type import NodeType
from app.core.domain.models.device.hub import Hub
from app.core.domain.models.device.node import Node
from app.core.domain.services.device.registry_gate_service import RegistryCheck, RegistryGateService
from app.core.ports.repositories.hub_repository import HubRepository
from app.core.ports.repositories.node_repository import NodeRepository

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ReportedPair:
    """보고 한 건이 알리는 (허브, 노드) — `upsert_hub_and_node` 의 세 인자와 같다."""

    hub_mac: str
    node_mac: str
    node_type: str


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

    def upsert_hub_and_node(
        self, hub_mac: str, node_mac: str, node_type: str, *, now: datetime
    ) -> tuple[Hub, Node]:
        """보고 한 건의 허브와 그 밑 노드를 존재 보장한다. **대장에 있는 물건만이다.**

        **대장 확인 둘을 먼저 끝내고 쓰기 둘을 뒤에 몬다.** 부르는 쪽
        (`ReportService.process_report`)이 보고 한 건을 트랜잭션 하나로 묶으므로 허브 행
        잠금은 허브 쓰기부터 커밋까지 간다 — 그 사이에 읽기가 끼면 그만큼 길어진다.

        **허브를 다시 읽지 않는다.** 노드의 소속은 방금 쓴 허브(`announce` 의 RETURNING)
        에서 바로 잡는다 — 허브 쓰기가 이 메서드 안에 있으니 상위 허브가 없는 갈래도 없다.

        **노드가 거부돼도 허브 쓰기는 한다.** 허브는 대장을 지났고 보고를 보냈으니 살아
        있다 — 노드 판정과 무관한 사실이다. 거부는 허브를 쓴 뒤 그대로 올린다.

        **`announce` 가 `None` 을 돌려주면 소속을 못 채운 것이다** — 이미 다른 허브가
        주인이거나, 사람이 떼어 무소속(`hub_id IS NULL`)이라 소속이 사람의 배치로만
        생겨야 하기 때문이다. 그 사실을 `NODE_HUB_MISMATCH` 로 올리고 원인을 갈라
        로그에 남긴다. 이 예외는 `ReportService.process_report` 가 삼키므로 MQTT 수신
        루프는 안 죽는다 — 다만 그 리포트의 리딩은 저장되지 않는다(게이트 거부와 같은 대가).

        Raises:
            AppException: 허브나 노드 MAC 이 대장에 없거나 폐기됐거나 **대장이 적은 종류와
                다르면** 게이트 거부(`RegistryGateService.require_in_registry`). 소속을 못
                채우면(다른 허브 소유 또는 무소속) NODE_HUB_MISMATCH.
            ValueError: `node_type` 이 `NodeType` 밖의 어휘면. 게이트가 종류를 재려면 그
                어휘를 먼저 접어야 해서 노드 대장 확인보다 앞에서 걸린다.
        """
        self.registry_gate.require_in_registry(hub_mac, expected=DeviceType.HUB, role="hub")
        node_rejection: AppException | ValueError | None = None
        try:
            # 좁은 어휘로 접어 넓은 어휘로 올린다. 값이 같아 항등이고(`test_device_type.py` 가
            # 값마다 잰다), 그 항등 덕에 매핑표 없이 게이트가 대장과 같은 축으로 비교할 수 있다.
            announced = DeviceType(NodeType(node_type).value)
            self.registry_gate.require_in_registry(node_mac, expected=announced, role="node")
        except (AppException, ValueError) as rejection:
            node_rejection = rejection
        hub = self.hub_repository.announce(Hub.provision(mac_address=hub_mac, now=now))
        if node_rejection is not None:
            raise node_rejection
        # `Node.provision` 이 `NodeType(node_type)` 으로 어휘를 거른다 — 여기서 안 거르면
        # 펌웨어가 보낸 원시 문자열이 그대로 SQL 까지 가 CHECK 위반으로 터진다
        # (포트 Raises 참조).
        node = self.node_repository.announce(
            Node.provision(hub_id=hub.id, mac_address=node_mac, node_type=node_type, now=now)
        )
        if node is None:
            self._log_hub_mismatch(node_mac=node_mac, hub_mac=hub_mac)
            raise AppException(DeviceErrorCode.NODE_HUB_MISMATCH)
        return hub, node

    def upsert_hubs(self, hub_macs: list[str], *, now: datetime) -> dict[str, Hub]:
        """`upsert_hub` 의 묶음판 — hub_status 용. 대장을 지난 허브만 **한 문장**으로 알린다.

        같은 MAC 은 한 번만 잰다. 돌려주는 것은 MAC → 허브이고, 대장이 거부한 MAC 은 없다
        (거부 사유는 대장 관문이 `device_announce_rejected` 로 남긴다).
        """
        macs = list(dict.fromkeys(hub_macs))
        verdicts = self.registry_gate.check_many([RegistryCheck(mac, DeviceType.HUB, "hub") for mac in macs])
        passed = sorted(
            mac for mac, verdict in zip(macs, verdicts, strict=True) if not isinstance(verdict, AppException)
        )
        return self.hub_repository.announce_many([Hub.provision(mac_address=mac, now=now) for mac in passed])

    def upsert_many(
        self, pairs: list[ReportedPair], *, now: datetime
    ) -> dict[ReportedPair, tuple[Hub, Node] | None]:
        """`upsert_hub_and_node` 의 묶음판 — 대장 한 번 · 허브 한 문장 · 노드 한 문장.

        쌍마다 결과는 단건과 같다: 둘 다 지나면 `(Hub, Node)`, 아니면 `None`.
          · 허브가 대장에 없으면 그 쌍은 `None` 이고 그 허브는 안 알린다
          · 노드만 거부되면(대장 · 잘못된 `node_type`) 허브는 알리고 그 쌍은 `None`
          · 노드가 다른 허브 소속이면 소속을 안 바꾸고 `None`(`_log_hub_mismatch`)

        한 묶음에 같은 노드가 여러 허브로 오면 단건을 차례대로 부른 것과 같게 판정한다:
        앞의 허브로 먼저 알리고, 소속이 안 맞으면 다음 허브로 한 번 더 알린다. 평소에는
        노드 문장이 하나이고, 노드가 허브를 옮기는 드문 묶음에서만 더 나간다.
        """
        # 1. 같은 보고가 여러 번 왔으면 한 번만 본다. 순서를 지키며 중복을 뺀다 — 뒤 단계가 앞의 허브를 먼저 본다.
        unique_pairs = list(dict.fromkeys(pairs))

        # 2. 대장에 물을 것을 모은다. 허브는 MAC 마다 한 번, 노드는 쌍마다 한 번이다.
        hub_macs: list[str] = []
        for pair in unique_pairs:
            if pair.hub_mac not in hub_macs:
                hub_macs.append(pair.hub_mac)
        hub_checks: list[RegistryCheck] = []
        for hub_mac in hub_macs:
            hub_checks.append(RegistryCheck(hub_mac, DeviceType.HUB, "hub"))

        # node_type 이 잘못된 쌍은 대장에 묻지 않고 거부한다. 단건도 같은 곳에서 먼저 막힌다.
        checked_pairs: list[ReportedPair] = []
        node_checks: list[RegistryCheck] = []
        for pair in unique_pairs:
            try:
                node_type = NodeType(pair.node_type)
            except ValueError:
                continue
            expected = DeviceType(node_type.value)
            checked_pairs.append(pair)
            node_checks.append(RegistryCheck(pair.node_mac, expected, "node"))

        # 3. 대장은 한 번만 읽는다. 허브를 먼저 판정하고, 노드는 허브가 지난 쌍만 판정한다 —
        #    단건이 허브 거부에서 멈춰 노드를 묻지 않는 것과 같다(거부 로그도 같아진다).
        devices = self.registry_gate.read_many(
            [check.mac_address for check in hub_checks] + [check.mac_address for check in node_checks]
        )
        registered_hub_macs: list[str] = []
        for hub_mac, check in zip(hub_macs, hub_checks, strict=True):
            if not isinstance(self.registry_gate.judge(check, devices), AppException):
                registered_hub_macs.append(hub_mac)

        passed_hubs = set(registered_hub_macs)
        registered_pairs: list[ReportedPair] = []
        for pair, check in zip(checked_pairs, node_checks, strict=True):
            if pair.hub_mac not in passed_hubs:
                continue
            if not isinstance(self.registry_gate.judge(check, devices), AppException):
                registered_pairs.append(pair)

        # 4. 대장을 지난 허브를 한 문장으로 알린다. 노드가 거부돼도 허브는 알린다(단건과 같다).
        #    MAC 순으로 넣어 워커 둘이 같은 허브들을 쓸 때 교착하지 않게 한다(판 문서 C4).
        hubs_to_announce: list[Hub] = []
        for hub_mac in sorted(registered_hub_macs):
            hubs_to_announce.append(Hub.provision(mac_address=hub_mac, now=now))
        hubs = self.hub_repository.announce_many(hubs_to_announce)

        # 5. 허브와 노드가 둘 다 지난 쌍을 노드마다 줄 세운다. 줄 안의 순서는 보고가 온 순서다.
        results: dict[ReportedPair, tuple[Hub, Node] | None] = {}
        for pair in unique_pairs:
            results[pair] = None
        queue_by_node: dict[str, list[ReportedPair]] = {}
        for pair in registered_pairs:
            if pair.hub_mac not in hubs:
                continue
            if pair.node_mac not in queue_by_node:
                queue_by_node[pair.node_mac] = []
            queue_by_node[pair.node_mac].append(pair)

        # 6. 한 바퀴마다 노드별로 줄의 맨 앞 쌍을 한 문장으로 알린다.
        #    평소에는 노드마다 쌍이 하나라 한 바퀴로 끝난다. 한 묶음 안에서 노드가 허브를
        #    옮겼을 때만 줄이 길어져 다음 바퀴가 돈다.
        while queue_by_node:
            this_round: dict[str, ReportedPair] = {}
            for node_mac, queue in queue_by_node.items():
                this_round[node_mac] = queue.pop(0)

            nodes_to_announce: list[Node] = []
            for node_mac in sorted(this_round):
                pair = this_round[node_mac]
                hub = hubs[pair.hub_mac]
                node = Node.provision(
                    hub_id=hub.id, mac_address=pair.node_mac, node_type=pair.node_type, now=now
                )
                nodes_to_announce.append(node)
            announced = self.node_repository.announce_many(nodes_to_announce)

            for node_mac, pair in this_round.items():
                node = announced.get(node_mac)
                if node is None:
                    # 이 허브로는 소속이 안 맞았다. 줄에 다음 허브가 남았으면 다음 바퀴에 그 허브로 알린다.
                    self._log_hub_mismatch(node_mac=pair.node_mac, hub_mac=pair.hub_mac)
                    if not queue_by_node[node_mac]:
                        del queue_by_node[node_mac]
                    continue

                results[pair] = (hubs[pair.hub_mac], node)
                # 노드가 이 허브에 붙었으니, 줄에 남은 다른 허브의 쌍은 소속이 안 맞는다.
                # 단건을 차례대로 불렀어도 그 쌍들은 같은 결과를 낸다.
                for later_pair in queue_by_node.pop(node_mac):
                    self._log_hub_mismatch(node_mac=later_pair.node_mac, hub_mac=later_pair.hub_mac)
        return results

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
