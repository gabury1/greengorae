#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case   [폴더: domain/services]
# 왜 이 레이어인가: 이름·폴더는 "domain service"지만 실제 역할은 유스케이스 조정자다.
#   생성자로 DeviceRepository '포트'를 주입받아, 노드 페어링/해제/조회라는 유스케이스를
#   도메인 규칙(validate_for_pairing의 판정)과 저장소 호출로 '조율'한다.
#   update_node_aircon 같은 쓰기 부작용을 포트 경유로 일으키므로(순수 아님) 순수 도메인
#   서비스 정의(부작용 없음)에 안 맞고, 포트+도메인만 조립하는 Application 특성에 부합한다.
# 의존 규칙: application은 ports·domain·common만 import (adapters·fastapi·sqlalchemy 직접 import 금지).
# 경계 점검: ✅ import는 common.error(크로스커팅)·domain.models.Node(도메인)·ports.DeviceRepository(포트)뿐.
#   구체 저장소 구현이 아니라 포트 추상에만 의존하고, 인바운드/아웃바운드 어댑터나 프레임워크를
#   직접 참조하지 않는다 → 의존 방향(바깥→안, 포트 경유) 준수.
#   ※ 순수성 관점 참고: 이 파일은 도메인 폴더에 있으나 I/O 조정을 하므로 개념상 application이며,
#     엄밀히는 app/core/application 아래로 옮기는 게 레이어-폴더 일치 측면에서 더 정확하다.
#═══════════════════════════════════════════════════════
"""노드 페어링 유스케이스 조정자.

목적: 센서/제어 노드를 에어컨 슬롯에 붙이고(pair) 떼는(unpair) 유스케이스를 담당.
핵심 책임:
  - validate_for_pairing: 노드 존재·타입 일치·에어컨 존재·같은 매장 소속·중복 페어링 여부를
    순서대로 판정해 잘못된 페어링을 원천 차단.
  - pair/unpair/unpair_slot/unpair_all: 저장소 상태(node.aircon_id) 변경을 포트 경유로 수행.
주요 협력자:
  - 포트: DeviceRepository (노드/에어컨/허브 조회 및 노드-에어컨 매핑 갱신).
  - 도메인: Node 모델.
  - 크로스커팅: AppException/DashboardErrorCode(에러 규약), 감사 로깅(_obs audit).
"""
import logging
from uuid import UUID

from app.common.error import AppException, DashboardErrorCode
from app.core.domain.models.device import Node
from app.core.ports.device_repository import DeviceRepository

logger = logging.getLogger(__name__)


class NodeService:
    def __init__(self, repo: DeviceRepository):
        self.repo = repo

    def validate_for_pairing(self, node_id: UUID, aircon_id: UUID, expected_type: str) -> Node:
        # 페어링 사전검증. 검사 순서가 의미를 가진다: 노드 존재 → 타입 일치 → 에어컨 존재 →
        # 같은 매장 소속 → 중복 여부. 각 단계가 서로 다른 에러코드를 내야 호출자가 원인을 구분한다.
        node = self.repo.find_node(node_id)
        if node is None:
            raise AppException(DashboardErrorCode.NODE_NOT_FOUND)

        # 예: 온도센서 슬롯에 제어노드를 붙이는 오배선을 막는다.
        if node.node_type != expected_type:
            raise AppException(DashboardErrorCode.NODE_TYPE_MISMATCH)

        aircon = self.repo.find_aircon_by_id(aircon_id)
        if aircon is None:
            raise AppException(DashboardErrorCode.AIRCON_NOT_FOUND)
        # 노드의 허브가 에어컨과 같은 매장(store_id)에 실제로 존재하는지로 '동일 매장' 소속을 검증.
        # 타 매장 노드를 남의 에어컨에 붙이는 것을 차단한다.
        hub = self.repo.find_hub(aircon.store_id, node.hub_id)
        if hub is None:
            raise AppException(DashboardErrorCode.NODE_NOT_IN_STORE)

        # 이미 '다른' 에어컨에 물린 노드만 거절. 같은 에어컨으로의 재페어링은 멱등 허용(에러 아님).
        if node.aircon_id is not None and node.aircon_id != aircon_id:
            raise AppException(DashboardErrorCode.NODE_ALREADY_PAIRED)

        return node

    def pair(self, node_id: UUID, aircon_id: UUID) -> None:
        self.repo.update_node_aircon(node_id, aircon_id)
        # 페어링은 되돌리기 어려운 매핑 변경이라 audit 로그그룹에 남긴다(누가 언제 어떤 매핑을 걸었나 추적용).
        logger.info(
            "노드 페어링",
            extra={"_obs": {
                "event": "node_paired",
                "log_group": "audit",
                "payload": {
                    "node_id": str(node_id),
                    "aircon_id": str(aircon_id),
                },
            }},
        )

    def unpair(self, node_id: UUID, aircon_id: UUID) -> None:
        node = self.repo.find_node(node_id)
        if node is None:
            raise AppException(DashboardErrorCode.NODE_NOT_FOUND)
        # '이 에어컨에 물려있지 않은' 노드를 떼려는 요청도 NOT_FOUND로 통일 처리.
        # (관계가 없으면 "떼어낼 대상 자체가 없다"고 보아 별도 에러코드를 두지 않음)
        if node.aircon_id != aircon_id:
            raise AppException(DashboardErrorCode.NODE_NOT_FOUND)
        self.repo.update_node_aircon(node_id, None)

    def unpair_slot(self, aircon_id: UUID, node_type: str) -> None:
        # 새 노드를 슬롯에 붙이기 전 기존 점유 노드를 비우는 용도. 슬롯이 이미 비어있으면 조용히 no-op.
        existing = self.repo.find_node_by_aircon_and_type(aircon_id, node_type)
        if existing is not None:
            self.repo.update_node_aircon(existing.id, None)

    def unpair_all(self, aircon_id: UUID) -> int:
        return self.repo.clear_nodes_by_aircon(aircon_id)

    def list_unassigned(self, store_id: UUID) -> list[Node]:
        return self.repo.find_unassigned_nodes(store_id)
