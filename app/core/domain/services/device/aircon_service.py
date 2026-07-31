"""에어컨(Aircon) 관리 서비스.

목적: 대시보드에서 오는 에어컨 등록/수정/삭제/조회 요청을 처리한다.
핵심책임: 상위 존재조건(매장·에어컨 존재) 검증 후 영속화를 저장소 포트에 위임.
협력자:
  - ports.AirconRepository : 에어컨 영속화·조회 통로(구현은 outbound 어댑터가 주입).
  - ports.StoreRepository : 매장 존재 확인 전용 통로.
  - domain.models.device.aircon.Aircon / composite.AirconWithNodesView : 반환 도메인 타입.
  - common.error.AppException/DeviceErrorCode/StoreErrorCode : 검증 실패를 도메인 에러코드로 표현.
"""

from datetime import datetime
from decimal import Decimal
from typing import Callable
from uuid import UUID

from app.common.error import AppException, DeviceErrorCode, StoreErrorCode
from app.core.domain.models.device.aircon import Aircon
from app.core.ports.contracts.composite import AirconWithNodesView
from app.core.ports.queries.device_queries import DeviceQueries
from app.core.ports.repositories.aircon_repository import AirconRepository
from app.core.ports.repositories.store_repository import StoreRepository


class AirconService:
    def __init__(
        self,
        aircon_repository: AirconRepository,
        device_queries: DeviceQueries,
        store_repository: StoreRepository,
    ):
        # 구체 DB 클래스가 아닌 포트 추상만 주입받아 의존성 역전을 유지.
        # 정본(엔티티 계약)과 조회(조인 투영)를 따로 받는다 — 같은 어댑터가 둘 다 만족하지만
        # 시그니처가 "이 서비스가 어느 계약을 쓰는가"를 말하게 둔다.
        self.aircon_repository = aircon_repository
        self.device_queries = device_queries
        self.store_repository = store_repository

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
        # 매장 확인이 `register` 보다 먼저다 — 순서를 바꾸면 "없는 매장 + 잘못된 값"이
        # 404 대신 400 이 된다.
        if not self.store_repository.store_exists(store_id):
            raise AppException(StoreErrorCode.STORE_NOT_FOUND)
        # 엔티티가 자기를 만든다 — 식별자·시각·값 규칙이 전부 여기서 선다.
        # ⚠️ 이 배선으로 생성 경로에 값 검사가 처음 걸린다(전에는 어댑터가 원값을 그대로
        #    INSERT 했다): 목록 밖 protocol → UNSUPPORTED_PROTOCOL(400), name/brand 는
        #    trim 되고 공백뿐이면 AIRCON_PROFILE_FIELD_EMPTY(400).
        #    전에는 그 에어컨이 만들어진 뒤 IR 설정 시점에 터졌다(`decode_type_for`).
        aircon = Aircon.register(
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
        return self.aircon_repository.update(aircon_id, mutate, store_id=store_id)

    def delete(self, store_id: UUID, aircon_id: UUID) -> None:
        # 삭제도 매장 스코프로 존재확인 후 진행(타 매장 리소스 삭제 차단).
        if self.aircon_repository.find(aircon_id, store_id=store_id) is None:
            raise AppException(DeviceErrorCode.AIRCON_NOT_FOUND)
        self.aircon_repository.delete_aircon(aircon_id)

    def get_detail(self, store_id: UUID, aircon_id: UUID) -> AirconWithNodesView | None:
        # 조회는 예외 없이 None 패스스루 — 존재판정을 호출측(어댑터)에 위임.
        return self.device_queries.find_aircon_with_nodes(store_id, aircon_id)

    def list_by_store(self, store_id: UUID) -> list[AirconWithNodesView]:
        return self.device_queries.find_aircons_with_nodes(store_id)
