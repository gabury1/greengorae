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

주요 협력자
- `HubRepository` / `NodeRepository`(포트): 존재 보장 슬롯(`announce`)과 허브 조회.
- `DeviceRepository`(포트): 대장 정본. 게이트가 R 슬롯(`find`) 하나만 쓴다 — 이 서비스는
  대장을 **읽기만** 한다(쓰기는 사람의 창구인 등록 유즈케이스 몫이다).
- `Hub` / `Node`(엔티티): 값 규칙과 초기 상태의 정본(`provision`). 반환 타입이기도 하다.
- `MacAddress`(값객체): 펌웨어 표기를 대장의 자연키 표기로 접는다.
- `AppException` / `DeviceErrorCode`: 허브 부재와 게이트 거부를 도메인 에러로 표현.
"""

import logging
from datetime import datetime

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device.enums.device_type import DeviceType
from app.core.domain.models.device.enums.node_type import NodeType
from app.core.domain.models.device.hub import Hub
from app.core.domain.models.device.node import Node
from app.core.domain.models.device.values.mac_address import MacAddress
from app.core.ports.repositories.device_repository import DeviceRepository
from app.core.ports.repositories.hub_repository import HubRepository
from app.core.ports.repositories.node_repository import NodeRepository

logger = logging.getLogger(__name__)


class DeviceAssignmentService:
    def __init__(
        self,
        hub_repository: HubRepository,
        node_repository: NodeRepository,
        device_repository: DeviceRepository,
    ):
        self.hub_repository = hub_repository
        self.node_repository = node_repository
        self.device_repository = device_repository

    def upsert_hub(self, mac_address: str, *, now: datetime) -> Hub:
        """최초 접속한 허브를 존재 보장한다. **대장에 있는 물건만이다.**

        **이름·펌웨어·상태·id 를 여기서 짓지 않는다** — `Hub.provision` 이 정본이다.
        같은 규칙을 여기서 한 번 더 지으면 두 벌이 되고, 두 벌이면 한쪽만 자란다.

        Raises:
            AppException: 대장에 없으면 DEVICE_NOT_REGISTERED, 폐기됐으면 DEVICE_RETIRED,
                대장이 적은 종류가 허브가 아니면 DEVICE_TYPE_MISMATCH (`_require_in_registry`).
        """
        self._require_in_registry(mac_address, expected=DeviceType.HUB, role="hub")
        return self.hub_repository.announce(Hub.provision(mac_address=mac_address, now=now))

    def upsert_node(self, hub_mac: str, node_mac: str, node_type: str, *, now: datetime) -> Node:
        """상위 허브 밑에 노드를 존재 보장한다. **대장에 있는 물건만이다.**

        게이트가 허브 조회보다 앞에 선다 — 모르는 물건은 어느 허브 밑인지 따지기 전에
        돌려보낸다. 상위 허브 쪽 MAC 은 여기서 다시 안 잰다: `hubs` 에 줄이 있다는 것이
        곧 그 MAC 이 게이트를 지났다는 뜻이고(배치 줄을 만드는 길이 `upsert_hub` 뿐이다),
        한 번 더 조회하면 리포트 한 건에 대장 조회가 두 번 난다.

        Raises:
            AppException: 노드 MAC 이 대장에 없거나 폐기됐거나 **대장이 적은 종류와 다르면**
                게이트 거부(`_require_in_registry`). 상위 허브가 없으면 HUB_NOT_FOUND.
            ValueError: `node_type` 이 `NodeType` 밖의 어휘면. 게이트가 종류를 재려면 그
                어휘를 먼저 접어야 해서 `Node.provision` 보다 앞에서 걸린다 — 던지는 예외는
                같다.
        """
        # 좁은 어휘로 접어 넓은 어휘로 올린다. 값이 같아 항등이고(`test_device_type.py` 가
        # 값마다 잰다), 그 항등 덕에 매핑표 없이 게이트가 대장과 같은 축으로 비교할 수 있다.
        announced = DeviceType(NodeType(node_type).value)
        self._require_in_registry(node_mac, expected=announced, role="node")
        hub = self.hub_repository.find_by(mac_address=hub_mac)
        # WHY: 상위 허브가 없는 노드는 소속이 없는 고아가 되므로 등록 자체를 거부한다.
        if hub is None:
            raise AppException(DeviceErrorCode.HUB_NOT_FOUND)
        # `Node.provision` 이 `NodeType(node_type)` 으로 어휘를 거른다 — 여기서 안 거르면
        # 펌웨어가 보낸 원시 문자열이 그대로 SQL 까지 가 CHECK 위반으로 터진다
        # (포트 Raises 참조).
        return self.node_repository.announce(
            Node.provision(hub_id=hub.id, mac_address=node_mac, node_type=node_type, now=now)
        )

    # ── 게이트 ────────────────────────────────────────────────────────────

    def _require_in_registry(self, mac_address: str, *, expected: DeviceType, role: str) -> None:
        """대장에 살아 있는 물건인가 — 아니면 거부한다.

        표기가 안 맞는 MAC 도 같은 거부로 접는다. 대장의 PK 는 canonical 표기라
        (`MacAddress`) 접히지 않는 값은 **어떤 대장 줄과도 못 맞고**, 그대로 저장소까지
        내려보내면 조회가 조용히 0행이 되거나 FK 가 500 으로 터진다. 사유만 갈라 남긴다.

        **종류까지 잰다.** 저장 제약은 축이 둘인데(존재 + 종류, 복합 FK 둘) 이 게이트가
        한쪽만 서면 나머지 축의 거절이 그대로 `IntegrityError` 로 올라간다 — 이 게이트가
        없애려던 바로 그 실패 모양이다. 대장은 사람이 적는 것이고 신고는 기기가 하는 것이라
        둘이 갈리는 경로가 실재한다: 다시 구워 종류가 바뀐 기기를 대장 전환 없이 꽂는 것.

        Args:
            mac_address: 기기가 보고해 온 표기 그대로의 MAC.
            expected: 이 신고가 주장하는 종류. 대장이 적어 둔 것과 다르면 거부한다.
            role: 로그에 남길 자리 이름(`hub` · `node`). 거부된 MAC 이 허브로 왔는지
                노드로 왔는지가 현장에서 다른 행동을 부른다.

        Raises:
            AppException: DEVICE_NOT_REGISTERED(대장에 없거나 표기가 MAC 이 아니다) ·
                DEVICE_RETIRED(폐기된 물건이 다시 꽂혔다) ·
                DEVICE_TYPE_MISMATCH(대장이 적은 종류와 신고가 다르다).
        """
        try:
            key = MacAddress(value=mac_address)
        except ValueError:
            self._reject(mac_address, role=role, reason="malformed_mac")
            raise AppException(DeviceErrorCode.DEVICE_NOT_REGISTERED)

        device = self.device_repository.find(mac_address=key)
        if device is None:
            self._reject(key.value, role=role, reason="unregistered")
            raise AppException(DeviceErrorCode.DEVICE_NOT_REGISTERED)
        # 판정을 여기서 다시 적지 않는다(`retired_at is not None`) — 폐기의 뜻이 바뀌는 날
        # 한쪽만 고치는 사고가 난다. 정본은 도메인의 `is_retired_state` 다.
        if device.is_retired():
            self._reject(key.value, role=role, reason="retired")
            raise AppException(DeviceErrorCode.DEVICE_RETIRED)
        if device.device_type is not expected:
            self._reject(key.value, role=role, reason="type_mismatch")
            raise AppException(
                DeviceErrorCode.DEVICE_TYPE_MISMATCH,
                detail=(
                    f"대장은 {device.device_type.value} 로 적혀 있는데 {expected.value} 로 보고해 왔습니다"
                ),
            )

    def _reject(self, mac_address: str, *, role: str, reason: str) -> None:
        """거부를 관측 가능하게 남긴다 — **MAC 과 사유가 함께 있어야 쓸모가 있다.**

        유일한 호출부(`ReportService.process_report`)가 이 예외를 **삼킨다** — 리포트
        파이프라인을 멈추지 않기 위해서다. 그래서 거부의 흔적은 응답이 아니라 이 로그뿐이고,
        여기가 비면 *"기기를 꽂았는데 대시보드에 안 뜬다"* 의 원인을 밖에서 못 가린다.

        `log_group` 이 `security` 인 것은 이 판정이 **모르는 하드웨어가 조용히 들어오는
        것을 막는 문**이기 때문이다(`auth_token_reuse` 와 같은 결). 리포트 수신 자체를
        세는 `telemetry` 와 섞으면 거부가 정상 트래픽에 묻힌다.
        """
        logger.info(
            "대장에 없는 기기의 보고를 거부했다",
            extra={
                "_obs": {
                    "event": "device_announce_rejected",
                    "log_group": "security",
                    "payload": {"mac_address": mac_address, "role": role, "reason": reason},
                }
            },
        )
