"""허브(Hub) 등록·해제·조회 서비스.

핵심 책임:
  - register/unregister: 허브를 매장에 귀속/해제하고, 그 사실을 audit 로그로 남긴다.
  - get_detail/list_by_store/get_by_id/list_unregistered: 조회 위임(read-through).
주요 협력자:
  - HubRepository(포트): 허브 영속성 I/O의 유일한 출구.
  - NodeRepository(포트): 해제 시 하위 노드↔에어컨 매핑을 끊는다(`unpair_all`).
    2026-08-02 에 돌아왔다 — 그 문장은 한때 원자 `HubRepository.release` 안에 있었고,
    그 이유는 원자성이 아니라 **트랜잭션 경계가 어댑터에만 있어서**였다.
  - UnitOfWork(포트): 위 둘을 한 트랜잭션으로 묶는 경계. 갈려 있으면 그 사이에 낀
    페어링이 "매장 밖 허브의 노드가 옛 매장 에어컨을 가리키는" 행을 남긴다.
  - StoreQueries(조회 포트): 등록 대상 매장의 존재 확인(`exists`). 정본이 아니라
    조회 갈래인 근거는 `ports/queries/store_queries.py` 의 `exists` docstring.
  - Hub / HubWithNodesView(도메인 모델): 반환 타입.
  - AppException/DeviceErrorCode/StoreErrorCode(크로스커팅): 동작 실패를 표준 에러로 표현.
"""

import logging
from datetime import datetime
from uuid import UUID

from app.common.error import AppException, DeviceErrorCode, StoreErrorCode
from app.core.domain.models.device.hub import Hub
from app.core.ports.contracts.composite import HubWithNodesView
from app.core.ports.queries.device_queries import DeviceQueries
from app.core.ports.queries.store_queries import StoreQueries
from app.core.ports.repositories.hub_repository import HubRepository
from app.core.ports.repositories.node_repository import NodeRepository
from app.core.ports.repositories.store_scope import ANY_STORE
from app.core.ports.unit_of_work import UnitOfWork


logger = logging.getLogger(__name__)


class HubService:
    def __init__(
        self,
        hub_repository: HubRepository,
        node_repository: NodeRepository,
        device_queries: DeviceQueries,
        store_queries: StoreQueries,
        unit_of_work: UnitOfWork,
    ):
        self.hub_repository = hub_repository
        self.node_repository = node_repository
        self.device_queries = device_queries
        self.store_queries = store_queries
        self.unit_of_work = unit_of_work

    def register(self, mac_address: str, store_id: UUID, name: str, *, now: datetime) -> Hub:
        hub = self.hub_repository.find_by(mac_address=mac_address)
        # MAC로 못 찾음 = 애초에 공장/부트스트랩 등록 자체가 안 된 허브.
        # (이미 등록됨이 아니라 '미등록 허브가 없다'는 의미의 에러코드)
        if hub is None:
            raise AppException(DeviceErrorCode.HUB_NOT_UNREGISTERED)
        # store_id가 이미 박혀 있으면 다른 매장이 선점한 상태 → 중복 등록 차단.
        # (이 판정은 아래 U 의 락 술어 `store_id IS NULL` 로도 한 번 더 걸린다 —
        #  여기 있는 이유는 409 라는 에러코드를 주기 위해서다. 이 읽기와 락 사이에
        #  다른 매장이 채가는 경쟁에서는 저장소가 404 를 낸다.)
        if hub.store_id is not None:
            raise AppException(DeviceErrorCode.HUB_ALREADY_REGISTERED)
        # 무결성은 DB FK(fk_hubs_store_id_stores)가 지킨다 — 여기서 선검증하는 건
        # IntegrityError(500) 대신 STORE_NOT_FOUND(404)를 주기 위해서다(aircon_service.create와 동일).
        if not self.store_queries.exists(store_id):
            raise AppException(StoreErrorCode.STORE_NOT_FOUND)
        # 소속 배정과 이름 붙이기가 **한 콜백·한 트랜잭션**이다. 전에는
        # update_hub_store → update_hub_name 두 트랜잭션이라 그 사이에서 죽으면
        # 이름 없는(=MAC 이 이름인) 등록 상태가 커밋된 채 남았다.
        # 잠그는 술어가 `store_id IS NULL` 이라 "미등록인 것만 등록한다"가 SQL 에 있다.
        self.hub_repository.update(
            store_id=None,
            hub_id=hub.id,
            mutate=lambda h: h.assign_to_store(store_id, name=name, now=now),
        )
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
        #
        # ⚠️ U 가 돌려준 저장값(`RETURNING *`)으로 바꾸지 말 것 — **이 반환값은 DTO 없이
        # 그대로 `POST /dashboard/stores/{store_id}/hubs` 의 응답 본문**이고, 위
        # `find_by` 가 담아 준 `status` 는 표시 판정(`effective_status`)이다. 저장값으로
        # 바꾸면 40분 전에 죽은 허브를 등록했을 때 화면에 나가던 `"OFFLINE"` 이 조용히
        # `"ONLINE"` 으로 바뀐다(저장 컬럼은 `ONLINE` 인 채고 임계만 넘긴 상태라서다).
        # 표시 갈래를 조회 포트로 옮기는 것은 이 항목의 범위가 아니다 — b05df23 이 같은
        # 자리를 명시적으로 유예해 뒀다. 그때 이 줄도 함께 걷힌다.
        return hub.model_copy(update={"store_id": store_id, "name": name})

    def unregister(self, hub_id: UUID, store_id: UUID, *, now: datetime) -> int:
        # store_id까지 매칭해 조회 = 남의 매장 허브를 해제하지 못하게 하는 소유권 가드.
        # (경계는 아래 U 의 락 술어에도 함께 걸린다 — 여기서 읽는 이유는 audit 로그에
        #  실을 MAC 을 얻기 위해서다. U 는 갱신된 허브를, `unpair_all` 은 rowcount 만
        #  돌려준다. 이 읽기는 `UnitOfWork` 블록 **밖**이다 — R 슬롯은 자기 세션을 따로
        #  열어 합류하지 않으므로 안에 둬도 같은 트랜잭션이 아니다.)
        hub = self.hub_repository.find(store_id=store_id, hub_id=hub_id)
        if hub is None:
            raise AppException(DeviceErrorCode.HUB_NOT_FOUND)
        # 소속 해제와 하위 노드↔에어컨 매핑 해제가 한 트랜잭션이다 — 갈려 있으면
        # 그 사이에 낀 페어링이 "매장 밖 허브의 노드가 옛 매장 에어컨을 가리키는" 행을 남긴다.
        # 한때 이 묶음은 원자 `HubRepository.release` 였다. 묶여 있던 이유가 원자성이
        # 아니라 트랜잭션 경계가 어댑터에만 있어서였고, `UnitOfWork` 가 그것을 지므로
        # 조율이 이 자리로 올라왔다(2026-08-02).
        #
        # ⚠️ **잠그는 순서 hubs → nodes 를 뒤집지 마라.** U 가 hubs 행을 `FOR UPDATE` 로
        # 잡은 뒤에 nodes 를 쓴다. `NodeRepository.claim_slot` 이 hubs 를 `FOR SHARE` 로
        # 먼저 잡으므로 뒤집으면 그 둘이 데드락한다.
        # ✅ 반대편 쓰기도 닫혀 있다(2026-07-31) — `claim_slot` 이 페어링 UPDATE 의
        # WHERE 에 hubs 조인 + 매장 술어를 넣고 hubs 행을 먼저 잠근다. 전에는 페어링
        # 검증 통과 직후 이 해제가 커밋되면 뒤이은 그 UPDATE 가 같은 행을 만들었다
        # (포트 `claim_slot` docstring 에 두 방향의 결말).
        with self.unit_of_work:
            # 소속 해제 판정·대입은 엔티티가 진다(`Hub.release_from_store` — 멱등).
            # 전에는 같은 규칙이 어댑터 SQL 에 따로 살았고 그 메서드는 호출자가 0이었다.
            self.hub_repository.update(
                store_id=store_id,
                hub_id=hub_id,
                mutate=lambda h: h.release_from_store(now=now),
            )
            count = self.node_repository.unpair_all(hub_id=hub_id)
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

    def get_detail(self, store_id: UUID, hub_id: UUID) -> HubWithNodesView | None:
        return self.device_queries.find_hub_with_nodes(store_id, hub_id)

    def list_by_store(self, store_id: UUID) -> list[Hub]:
        return self.hub_repository.find_all(store_id=store_id)

    def get_by_id(self, hub_id: UUID) -> Hub | None:
        # 경계 없는 조회를 **말한다**. 이 경로(resolve_mac)는 MQTT 발행 토픽을 만들려고
        # hub_id 를 MAC 으로 푸는 자리라 매장 맥락 자체가 없다 — 명령 발행 인가는
        # 그 위(라우터·usecase)에서 이미 끝나 있다.
        return self.hub_repository.find(store_id=ANY_STORE, hub_id=hub_id)

    def resolve_mac(self, hub_id: str) -> str:
        """허브 식별자를 MAC으로 해석한다 — UUID면 매핑을 조회하고, 아니면 이미 MAC으로 본다.

        허브 신원 해석 규칙: 외부에서 들어오는 허브 식별자는 UUID(내부 id)와
        MAC(허브가 스스로 쓰는 주소) 두 형식을 모두 허용한다. UUID면 매핑을 조회해
        MAC으로 바꾸고, 매핑이 없으면 HUB_NOT_FOUND로 승격한다.
        발행 토픽이 MAC 기준이므로 이 해석을 건너뛰면 명령이 유실된다.
        """
        # UUID 파싱 성공/실패를 형식 판별기로 사용 — 실패(ValueError)면 MAC 형식 문자열로 취급해
        # DB 조회 없이 그대로 통과시킨다(허브가 이미 MAC을 보낸 경로 지원).
        try:
            hub_uuid = UUID(hub_id)
        except ValueError:
            return hub_id  # 이미 MAC 형식
        hub = self.get_by_id(hub_uuid)
        if hub is None:
            # 유효한 UUID지만 매핑 없음 = 도메인 에러로 승격(호출측 유스케이스가 일관된 에러 처리).
            raise AppException(DeviceErrorCode.HUB_NOT_FOUND)
        return hub.mac_address

    def list_unregistered(self) -> list[Hub]:
        # `None` = `store_id IS NULL`(미등록 풀). "필터 없음"이 아니다 — 전역은 ANY_STORE 다.
        return self.hub_repository.find_all(store_id=None)
