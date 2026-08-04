"""노드 페어링 서비스.

목적: 센서/제어 노드를 에어컨 슬롯에 붙이고(pair) 떼는(unpair) 동작을 담당.
핵심 책임:
  - validate_for_pairing: 노드 존재·타입 일치·에어컨 존재·같은 매장 소속·중복 페어링 여부를
    순서대로 판정해 잘못된 페어링을 원천 차단.
  - pair/unpair: 저장소 상태(node.aircon_id) 변경을 포트 경유로 수행.
    (에어컨 폐기 시의 일괄 해제였던 `unpair_all` 은 `AirconRepository.delete`(정본 D)
     안으로, 슬롯 비우기였던 `unpair_slot` 은 원자 `NodeRepository.claim_slot` 안으로
     흡수됐다 — 조회·해제·점유가 갈리면 그 틈이 각각 FK 사고 창과 TOCTOU 창이다.)
주요 협력자:
  - 포트: NodeRepository (노드 조회 및 노드-에어컨 매핑 갱신) ·
    AirconRepository (페어링 대상 에어컨 존재 확인) · HubRepository (같은 매장 소속 확인).
  - 도메인: Node 모델.
  - 크로스커팅: AppException/DeviceErrorCode(에러 규약), 감사 로깅(_obs audit).
"""

import logging
from datetime import datetime
from uuid import UUID

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device.hub import Hub
from app.core.domain.models.device.node import Node
from app.core.domain.services.device.pairing_service import PairingService
from app.core.ports.repositories.aircon_repository import AirconRepository
from app.core.ports.repositories.hub_repository import HubRepository
from app.core.ports.repositories.node_repository import NodeRepository
from app.core.ports.repositories.store_scope import ANY_STORE

logger = logging.getLogger(__name__)


class NodeService:
    def __init__(
        self,
        node_repository: NodeRepository,
        aircon_repository: AirconRepository,
        hub_repository: HubRepository,
    ):
        self.node_repository = node_repository
        self.aircon_repository = aircon_repository
        self.hub_repository = hub_repository

    def validate_for_pairing(
        self,
        node_id: UUID,
        aircon_id: UUID,
        expected_type: str,
    ) -> Node:
        # 페어링 사전검증. 판정 규칙 자체는 PairingService(순수 도메인)가 소유하고,
        # 여기서는 저장소 조회(I/O)만 하며 조회 결과를 정책에 넘겨 판정시킨다.
        # 조회↔판정 인터리브 순서가 계약: 노드 존재/타입 확인 뒤라야 hub 조회가 안전하다.
        node = self.node_repository.find(node_id)
        PairingService.check_node(node, expected_type)

        # 레포 전체에서 유일한 정당 전역 조회다 — 노드→에어컨 역참조라 매장을 아직 모른다.
        # 경계는 바로 아래에서 친다: 찾은 aircon.store_id 로 hub 를 다시 조회한다.
        aircon = self.aircon_repository.find(store_id=ANY_STORE, aircon_id=aircon_id)
        # aircon이 없으면 hub 조회가 불가하므로 None을 넘긴다(정책이 AIRCON_NOT_FOUND 먼저 발동).
        # 타 매장 노드를 남의 에어컨에 붙이는 것을 hub 존재로 차단한다.
        hub = (
            self.hub_repository.find(store_id=aircon.store_id, hub_id=node.hub_id)
            if aircon is not None
            else None
        )
        PairingService.check_placement(node, aircon, hub, aircon_id)

        return node

    def pair(self, node_id: UUID, aircon_id: UUID, *, now: datetime) -> None:
        # 슬롯 비우기(구 `unpair_slot`)와 점유가 한 원자 안이다 — 그 둘이 갈려 있으면
        # 사이에 낀 요청이 같은 슬롯을 채워 부분 유니크가 걸린다(구 어댑터 주석의 TOCTOU).
        # 매장 경계도 이 원자가 쓰는 문장의 WHERE 로 진다 — 위 검증은 좋은 에러 메시지를
        # 위한 것이고, "허브가 아직 이 매장 소속인가"의 최종 판정은 쓰기 시점에 있다.
        self.node_repository.claim_slot(aircon_id=aircon_id, node_id=node_id, now=now)
        # 페어링은 되돌리기 어려운 매핑 변경이라 audit 로그그룹에 남긴다(누가 언제 어떤 매핑을 걸었나 추적용).
        logger.info(
            "노드 페어링",
            extra={
                "_obs": {
                    "event": "node_paired",
                    "log_group": "audit",
                    "payload": {
                        "node_id": str(node_id),
                        "aircon_id": str(aircon_id),
                    },
                }
            },
        )

    def unpair(self, node_id: UUID, aircon_id: UUID, *, now: datetime) -> None:
        # 소속 판정이 U 의 락 안으로 들어왔다 — 전에는 `find_node` 로 읽어 판정한 뒤
        # 별도 트랜잭션으로 풀었고, 그 사이에 노드가 다른 에어컨으로 옮겨가면 **엉뚱한
        # 페어링을 푸는** 창이었다. 콜백은 잠근 행에서 복원한 엔티티를 받으므로
        # 판정과 쓰기 사이에 낄 틈이 없다. 대상 행 자체가 없으면 U 가 NODE_NOT_FOUND 를
        # 낸다(구 흐름의 선조회와 같은 코드다).
        def _release(node: Node) -> None:
            # '이 에어컨에 물려있지 않은' 노드를 떼려는 요청도 NOT_FOUND로 통일 처리.
            # (관계가 없으면 "떼어낼 대상 자체가 없다"고 보아 별도 에러코드를 두지 않음)
            # 판정은 노드가 진다 — 전에는 `pairing_service` 와 두 벌이었다(격자 §4).
            # `aircon_id=None` 이면 이전 코드(`node.aircon_id != aircon_id`)와 갈린다:
            # 미배정 노드를 None 으로 떼려는 호출이 전에는 통과했고 지금은 거부한다.
            # 지금 도달 불가다(유일 호출부인 라우터가 `aircon_id: UUID` 경로 파라미터를
            # 넘긴다). 거부하는 쪽이 옳다 — "아무 데도 안 물린 노드를 뗀다"는 뜻이 없다.
            if not node.is_paired_with(aircon_id):
                raise AppException(DeviceErrorCode.NODE_NOT_FOUND)
            node.unpair(now=now)

        self.node_repository.update(node_id, _release)

    def resolve_node_on_hub(self, *, mac_address: str, hub_id: str) -> Node:
        """명령을 보내기 전에 "그 노드가 그 허브 것인가" 를 묻고, 맞으면 그 노드를 준다.

        이 게이트가 없으면 경로의 MAC 이 **아무 검증 없이** `Command.target` 으로 나간다.
        MAC 한 글자가 틀려도, 남의 허브 노드여도, 매장에서 뺀 허브여도 명령은 발행되고
        요청자는 200 과 `cmd_id` 를 받는다 — 잘못 갔다는 것을 알 방법이 없다.

        허브를 먼저 보는 이유: 경로가 `/hubs/{hub_id}/nodes/{mac}` 이라 바깥 자원이 먼저이고,
        허브를 못 세우면 노드의 소속을 물을 대상 자체가 없다.

        Args:
            mac_address: 명령을 받을 노드의 MAC. 경로 파라미터라 형식 보장이 없다.
            hub_id: 허브 식별자. **UUID 와 MAC 둘 다 받는다** — `send_command` 가 이미
                그 자유를 허용하므로 여기서 좁히면 같은 요청이 문마다 다르게 받아들여진다.

        Returns:
            그 허브에 붙어 있는 노드.

        Raises:
            AppException: 허브가 없거나 **매장에 등록돼 있지 않으면** HUB_NOT_FOUND,
                그 MAC 의 노드가 없으면 NODE_NOT_FOUND, 노드가 다른 허브 것이면
                NODE_NOT_CONNECTED.
        """
        hub = self._find_hub(hub_id)
        # 매장에서 뺀 허브는 서비스 대상이 아니다. `unregister` 가 노드의 `hub_id` 를
        # 그대로 두므로 "매장 없는 허브의 노드" 가 실제로 남는다 — 그쪽으로 명령이 새는 것을
        # 여기서 막는다. 판정은 허브가 진다(`Hub.is_registered`).
        if hub is None or not hub.is_registered():
            raise AppException(DeviceErrorCode.HUB_NOT_FOUND)

        node = self.node_repository.find_by(mac_address=mac_address)
        if node is None:
            raise AppException(DeviceErrorCode.NODE_NOT_FOUND)
        # 판정은 노드가 진다(`Node.belongs_to_hub`). 여기는 조회와 순서만 소유한다.
        if not node.belongs_to_hub(hub.id):
            raise AppException(DeviceErrorCode.NODE_NOT_CONNECTED)
        return node

    def _find_hub(self, hub_id: str) -> Hub | None:
        """허브 식별자를 엔티티로 바꾼다 — UUID 면 id 조회, 아니면 MAC 자연키 조회.

        UUID 파싱 성공/실패를 형식 판별기로 쓰는 것은 `HubService.resolve_mac` 과 같은
        규칙이다. 두 곳이 같은 판별을 해야 같은 요청이 문마다 다르게 읽히지 않는다.
        """
        try:
            hub_uuid = UUID(hub_id)
        except ValueError:
            return self.hub_repository.find_by(mac_address=hub_id)
        # 매장 스코프를 안 좁힌다 — 요청자가 플랫폼 관리자라 전 매장이 대상이고,
        # 매장 소속 여부는 위에서 `is_registered()` 로 따로 본다.
        return self.hub_repository.find(store_id=ANY_STORE, hub_id=hub_uuid)

    def list_unassigned(self, store_id: UUID) -> list[Node]:
        # `aircon_id=None` 은 SQL NULL(= 미배정 풀)이다. **명시가 필수다** — 2026-08-01
        # 에 기본값이 `None`(IS NULL) 에서 `UNSET`(술어 없음)으로 바뀌었고, 생략하면
        # 이 자리가 조용히 "매장의 노드 전부"가 된다(그대로 응답 본문이 되는 목록이다).
        return self.node_repository.find_all(store_id=store_id, aircon_id=None)
