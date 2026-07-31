"""에어컨(aircons) 영속화를 위한 저장소 포트(계약).

구 `DeviceRepository`(허브·노드·에어컨 20개 메서드)를 엔티티 단위로 가른 셋 중 하나다.
가른 이유: 표준 CRUD 슬롯(find/find_by/find_all/create/update/delete)은 엔티티당 한
세트라, 세 엔티티가 한 클래스에 있으면 이름이 충돌해 슬롯화 자체가 성립하지 않는다.
이 판은 **가르기만** 한다 — 이름·시그니처·SQL 은 그대로다.

구현체는 PostgresAirconRepository(outbound 어댑터).
"""

from decimal import Decimal
from typing import Optional, Protocol, runtime_checkable
from uuid import UUID

from app.core.domain.models.device.aircon import Aircon


# runtime_checkable: 구조적 타이핑(덕 타이핑)이라 어댑터가 명시적 상속 없이도
# 이 계약을 만족하는지 isinstance로 런타임 검증 가능 — DI 배선 시 계약 위반 조기 발견용.
@runtime_checkable
class AirconRepository(Protocol):
    def insert_aircon(
        self,
        store_id: UUID,
        name: str,
        brand: str,
        protocol: str,
        rated_kw: Decimal,
        model: Optional[str] = None,
        install_location: Optional[str] = None,
    ) -> Aircon:
        """매장에 에어컨 한 대를 새로 만든다.

        Raises:
            AppException(DeviceErrorCode.DASHBOARD_AIRCON_NAME_TAKEN): 같은
                store_id 안에 동일한 name의 에어컨이 이미 있으면(uq_aircons_store_id_name).
            sqlalchemy.exc.IntegrityError: 이름 충돌이 아닌 다른 제약 위반
                (rated_kw는 양수여야 함, store_id가 존재하지 않는 매장을 가리키는 경우 등)은
                번역되지 않고 그대로 전파된다.
        """
        ...

    def update_aircon(self, store_id: UUID, aircon_id: UUID, fields: dict) -> Aircon:
        """aircon_id의 가변 필드를 갱신한다(대상은 store_id 소유 경계 안에서만).

        fields 중 도메인 화이트리스트(Aircon.MUTABLE_FIELDS)에 없는 키는 조용히 무시된다.

        Raises:
            AppException(DeviceErrorCode.DASHBOARD_AIRCON_NAME_TAKEN): fields의
                name이 같은 store_id 안 다른 에어컨과 충돌하면(uq_aircons_store_id_name).
            AppException(DeviceErrorCode.AIRCON_NOT_FOUND): fields가 화이트리스트와
                교집합이 없어 실제 UPDATE 없이 존재만 확인했는데 대상이 없거나, UPDATE
                시도 자체가 0행에 적용된 경우(사전확인과 쓰기 사이의 TOCTOU 포함).
            sqlalchemy.exc.IntegrityError: 이름 충돌이 아닌 다른 제약 위반은 번역되지
                않고 그대로 전파된다.
        """
        ...

    def delete_aircon(self, aircon_id: UUID) -> bool:
        """에어컨을 관련 제어 흔적(명령/판단/제어요청/정책)과 함께 hard delete한다.

        Returns:
            실제로 삭제된 행이 있으면 True, aircon_id에 해당하는 행이 애초에
            없었으면 False.
        """
        ...

    # store_id를 함께 받는 find_aircon: 테넌트(매장) 경계 안에서만 조회 → 타 매장 자원 접근 차단.
    def find_aircon(self, store_id: UUID, aircon_id: UUID) -> Optional[Aircon]: ...

    # find_aircon_by_id: 매장 경계 없이 전역 조회 — 내부 시스템 경로(노드→에어컨 역참조 등)용.
    def find_aircon_by_id(self, aircon_id: UUID) -> Optional[Aircon]: ...
