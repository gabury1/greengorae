"""domain · Service — 에어컨을 매장에 세우고 매장 경계 안에서만 만지게 가른다.

에어컨 등록·수정·폐기·조회의 상위 존재조건을 판정하고, 통과한 것만 저장소 포트로 내린다.
매장 존재 판정은 에어컨을 아직 세우기 전이라 붙일 인스턴스가 없고, 수정·폐기의 매장 경계
판정은 저장소의 잠그는 문장 안에서 다시 걸리므로, 어느 한 엔티티에도 담기지 않는다.

- create: 매장이 없으면 STORE_NOT_FOUND. 값 규칙은 걸지 않는다(`create` 본문 참조).
- update / decommission: 매장 경계 술어가 저장소의 잠그는 SELECT 안에 있어 판정과 쓰기가
  한 트랜잭션이다. 대상이 없거나 타 매장 것이면 저장소가 AIRCON_NOT_FOUND 를 던진다.
- get_detail / list_by_store: 조회 갈래를 그대로 흘린다 — 존재판정 없이 None·빈 목록.

주요 협력자
- `AirconRepository`(포트): 에어컨 정본 C·U·D. 술어 0행 시점에 AIRCON_NOT_FOUND 를 던진다.
- `DeviceQueries`(조회 포트): 노드까지 조인한 투영(`AirconWithNodesView`).
- `StoreQueries`(조회 포트): 매장 존재 확인(`exists`). 정본이 아니라 조회 갈래인 근거는
  `ports/queries/store_queries.py` 의 `exists` docstring — 존재 판정에 행 내용이 필요 없고,
  엔티티를 세우면 `create` 가 재구성 실패라는 새 실패 모드를 얻는다.
- 정본과 조회를 따로 받는다. 같은 어댑터가 둘 다 만족하지만, 시그니처가 "이 서비스가 어느
  계약을 쓰는가"를 말하게 둔다.
"""

from datetime import datetime
from decimal import Decimal
from typing import Callable
from uuid import UUID

from app.common.error import AppException, StoreErrorCode
from app.core.domain.models.device.aircon import Aircon
from app.core.ports.contracts.composite import AirconWithNodesView
from app.core.ports.queries.device_queries import DeviceQueries
from app.core.ports.queries.store_queries import StoreQueries
from app.core.ports.repositories.aircon_repository import AirconRepository


class AirconService:
    def __init__(
        self,
        aircon_repository: AirconRepository,
        device_queries: DeviceQueries,
        store_queries: StoreQueries,
    ):
        self.aircon_repository = aircon_repository
        self.device_queries = device_queries
        self.store_queries = store_queries

    def create(
        self,
        store_id: UUID,
        name: str,
        brand: str,
        protocol: str,
        rated_kw: Decimal,
        model: str | None = None,
        install_location: str | None = None,
        *,
        now: datetime,
    ) -> Aircon:
        # 무결성은 DB FK(fk_aircons_store_id_stores)가 지킨다 — 여기서 선검증하는 건
        # IntegrityError(500) 대신 STORE_NOT_FOUND(404)를 주기 위해서다.
        if not self.store_queries.exists(store_id):
            raise AppException(StoreErrorCode.STORE_NOT_FOUND)
        # 엔티티가 자기를 만든다 — 식별자·시각·초기 상태가 여기서 선다.
        # **값 규칙은 안 건다**(`register` 가 아니라 `register_as_submitted`). 목록 밖
        # protocol·공백 이름이 통과하고 앞뒤 공백도 안 다듬어진다. 그게 이 API 의 계약이고,
        # 조이는 판단은 별건으로 미뤄져 있다 — 근거와 켜는 법은 그 팩토리의 docstring 과
        # 백로그 F-15 에 있다.
        aircon = Aircon.register_as_submitted(
            store_id=store_id,
            name=name,
            brand=brand,
            protocol=protocol,
            rated_kw=rated_kw,
            model=model,
            install_location=install_location,
            now=now,
        )
        return self.aircon_repository.create(aircon)

    def update(
        self,
        store_id: UUID,
        aircon_id: UUID,
        mutate: Callable[[Aircon], None],
    ) -> Aircon:
        # 여기서 사전 존재확인을 하지 않는다 — 매장 경계 술어가 저장소의 잠그는 SELECT
        # 안에 있어 판정과 갱신이 한 트랜잭션에서 원자적으로 일어난다(TOCTOU 창 없음).
        # 대상이 없거나 타 매장 것이면 저장소가 AIRCON_NOT_FOUND 를 던진다.
        return self.aircon_repository.update(store_id=store_id, aircon_id=aircon_id, mutate=mutate)

    def decommission(self, store_id: UUID, aircon_id: UUID) -> int:
        # update 와 같은 이유로 사전 존재확인을 하지 않는다 — 매장 경계 술어가 저장소의
        # 잠그는 SELECT 와 삭제 문장 안에 있어, 경계 판정과 삭제가 한 트랜잭션에서
        # 원자적으로 일어난다.
        # 대상이 없거나 타 매장 것이면 저장소가 AIRCON_NOT_FOUND 를 던진다.
        # 반환은 함께 해제된 노드 수 — 라우터가 {"unpaired_nodes": n} 으로 내보낸다.
        #
        # 이름이 여기(폐기)와 포트(`delete`)에서 다른 것은 의도다 — 서비스는 도메인 사건을,
        # 저장소 포트는 저장 어휘를 말한다(`HubService.unregister` → 허브 포트, `NodeService.pair`
        # → `claim_slot` 과 같은 모양). 이 메서드가 조율을 안 하는 것도 의도다: nodes 해제·
        # 제어 흔적 정리·행 삭제의 순서는 락 순서에 매여 있어서 `UnitOfWork` 로 올릴 수 없다
        # (근거와 그 순서를 재는 테스트 이름은 포트 `delete` docstring 에 있다).
        return self.aircon_repository.delete(store_id=store_id, aircon_id=aircon_id)

    def get_detail(self, store_id: UUID, aircon_id: UUID) -> AirconWithNodesView | None:
        # 조회는 예외 없이 None 패스스루 — 존재판정을 호출측(어댑터)에 위임.
        return self.device_queries.find_aircon_with_nodes(store_id, aircon_id)

    def list_by_store(self, store_id: UUID) -> list[AirconWithNodesView]:
        return self.device_queries.find_aircons_with_nodes(store_id)
