# ══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case   [폴더: domain/services]
# 왜 이 레이어인가: 폴더는 domain/services지만, 이 클래스는 순수 규칙 판정에
#   그치지 않고 DeviceRepository '포트'를 통해 조회·쓰기 I/O를 조율하고 감사 로그를
#   남긴다(register/unregister = 허브 등록·해제 유스케이스의 완성). 부작용 없는 순수
#   도메인 서비스의 정의(시간·랜덤은 인자로, I/O 0)를 어기므로, 실제 역할은
#   도메인+포트를 엮어 하나의 유스케이스를 끝내는 애플리케이션 조정자다.
# 의존 규칙: 안쪽만 참조 — ports·domain·common만 import. adapters/fastapi/
#   sqlalchemy 등 구체 인프라 직접 import 금지(반드시 포트 경유).
# 경계 점검: ✅ import는 app.common.error(크로스커팅)·domain.models(Hub/HubWithNodes)·
#   ports.device_repository(계약)뿐 — 구체 어댑터·DB 라이브러리 0, 모든 I/O가
#   DeviceRepository 포트로만 나간다. 다만 파일 위치(domain/services)는 실제 역할
#   (application)과 불일치하는 배치 냄새 — 의존 방향 위반은 아니라 ✅ 유지.
# ═══════════════════════════════════════════════════════
"""허브(Hub) 등록·해제·조회 유스케이스.

핵심 책임:
  - register/unregister: 허브를 매장에 귀속/해제하고, 그 사실을 audit 로그로 남긴다.
  - get_detail/list_by_store/get_by_id/list_unregistered: 조회 위임(read-through).
주요 협력자:
  - DeviceRepository(포트): 모든 허브/노드 영속성 I/O의 유일한 출구.
  - Hub / HubWithNodes(도메인 모델): 반환 타입.
  - AppException/DashboardErrorCode(크로스커팅): 유스케이스 실패를 표준 에러로 표현.
"""

import logging
from uuid import UUID

from app.common.error import AppException, DashboardErrorCode
from app.core.domain.models.device import Hub
from app.core.domain.models.composite import HubWithNodes
from app.core.ports.device_repository import DeviceRepository


logger = logging.getLogger(__name__)


class HubService:
    def __init__(self, repo: DeviceRepository):
        self.repo = repo

    def register(self, mac_address: str, store_id: UUID, name: str) -> Hub:
        hub = self.repo.find_hub_by_mac(mac_address)
        # MAC로 못 찾음 = 애초에 공장/부트스트랩 등록 자체가 안 된 허브.
        # (이미 등록됨이 아니라 '미등록 허브가 없다'는 의미의 에러코드)
        if hub is None:
            raise AppException(DashboardErrorCode.HUB_NOT_UNREGISTERED)
        # store_id가 이미 박혀 있으면 다른 매장이 선점한 상태 → 중복 등록 차단.
        if hub.store_id is not None:
            raise AppException(DashboardErrorCode.HUB_ALREADY_REGISTERED)
        # 대상 매장이 없으면 배정 자체가 FK 고아 생성 — 삽입 전 선검증(aircon_service.create와 동일).
        # Hub.store_id엔 DB FK가 없어(orm/device.py) 이 앱 레벨 체크가 유일한 무결성 방벽이다.
        if not self.repo.store_exists(store_id):
            raise AppException(DashboardErrorCode.STORE_NOT_FOUND)
        self.repo.update_hub_store(hub.id, store_id)
        self.repo.update_hub_name(hub.id, name)
        logger.info(
            "허브 등록",
            extra={
                "_obs": {
                    "event": "hub_registered",
                    "log_group": "audit",
                    "payload": {
                        "store_id": str(store_id),
                        "hub_id": str(hub.id),
                        "hub_mac": hub.mac_address,
                    },
                }
            },
        )
        # DB를 다시 읽지 않고, 방금 적용한 값으로 in-memory 사본을 만들어 반환(왕복 절약).
        return hub.model_copy(update={"store_id": store_id, "name": name})

    def unregister(self, hub_id: UUID, store_id: UUID) -> int:
        # store_id까지 매칭해 조회 = 남의 매장 허브를 해제하지 못하게 하는 소유권 가드.
        hub = self.repo.find_hub(store_id, hub_id)
        if hub is None:
            raise AppException(DashboardErrorCode.HUB_NOT_FOUND)
        # store 분리 전에 하위 노드↔에어컨 매핑을 먼저 끊어 고아 매핑을 방지.
        count = self.repo.clear_nodes_aircon_by_hub(hub_id)
        self.repo.update_hub_store(hub_id, None)
        logger.info(
            "허브 해제",
            extra={
                "_obs": {
                    "event": "hub_unregistered",
                    "log_group": "audit",
                    "payload": {
                        "store_id": str(store_id),
                        "hub_id": str(hub_id),
                        "hub_mac": hub.mac_address,
                    },
                }
            },
        )
        return count  # 정리된 노드-에어컨 매핑 수

    def get_detail(self, store_id: UUID, hub_id: UUID) -> HubWithNodes | None:
        return self.repo.find_hub_with_nodes(store_id, hub_id)

    def list_by_store(self, store_id: UUID) -> list[Hub]:
        return self.repo.find_hubs_by_store(store_id)

    def get_by_id(self, hub_id: UUID) -> Hub | None:
        return self.repo.find_hub_by_id(hub_id)

    def list_unregistered(self) -> list[Hub]:
        return self.repo.find_unregistered_hubs()
