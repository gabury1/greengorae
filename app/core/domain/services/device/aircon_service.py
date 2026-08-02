"""에어컨(Aircon) 관리 서비스.

목적: 대시보드에서 오는 에어컨 등록/수정/삭제/조회 요청을 처리한다.
핵심책임: 상위 존재조건(매장·에어컨 존재) 검증 후 영속화를 저장소 포트에 위임.
협력자:
  - ports.AirconRepository : 에어컨 영속화·조회 통로(구현은 outbound 어댑터가 주입).
  - queries.StoreQueries : 매장 존재 확인 전용 통로(`exists`). 정본이 아니라 조회 갈래다 —
    존재 판정에 행 내용이 필요 없고, 엔티티를 세우면 아래 create 가 재구성 실패라는
    새 실패 모드를 얻는다(`ports/queries/store_queries.py` 의 `exists` docstring).
  - domain.models.device.aircon.Aircon / composite.AirconWithNodesView : 반환 도메인 타입.
  - common.error.AppException/StoreErrorCode : 검증 실패를 도메인 에러코드로 표현
    (AIRCON_NOT_FOUND 는 이제 저장소가 술어 0행 시점에 직접 던진다).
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
        # 구체 DB 클래스가 아닌 포트 추상만 주입받아 의존성 역전을 유지.
        # 정본(엔티티 계약)과 조회(조인 투영)를 따로 받는다 — 같은 어댑터가 둘 다 만족하지만
        # 시그니처가 "이 서비스가 어느 계약을 쓰는가"를 말하게 둔다.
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
        # protocol·공백 이름이 통과하고 앞뒤 공백도 안 다듬어진다. 그게 이 API 의 오늘
        # 계약이고, 조이는 판단은 별건으로 미뤄져 있다 — 근거와 켜는 법은 그 팩토리의
        # docstring 과 백로그 F-15 에 있다(은수 결정 2026-07-31).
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
        # 사전 존재확인이 없어졌다 — 매장 경계 술어가 저장소의 잠그는 SELECT 로 들어가
        # 판정과 갱신이 한 트랜잭션에서 원자적으로 일어난다(TOCTOU 창 소멸).
        # 대상이 없거나 타 매장 것이면 저장소가 AIRCON_NOT_FOUND 를 던진다.
        return self.aircon_repository.update(store_id=store_id, aircon_id=aircon_id, mutate=mutate)

    def decommission(self, store_id: UUID, aircon_id: UUID) -> int:
        # update 와 같은 이유로 사전 존재확인이 없어졌다 — 매장 경계 술어가 저장소의
        # 잠그는 SELECT 와 삭제 문장 안으로 들어가, 경계 판정과 삭제가 한 트랜잭션에서
        # 원자적으로 일어난다. 전에는 여기서 find 로 확인하고 매장 술어 없는
        # delete_aircon 을 다른 세션으로 불러 TOCTOU 창이 있었다.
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
