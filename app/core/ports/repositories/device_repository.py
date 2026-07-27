"""허브·노드·에어컨 영속화를 위한 저장소 포트(계약)."""

from decimal import Decimal
from typing import Optional, Protocol, runtime_checkable
from uuid import UUID

from app.core.domain.models.device.aircon import Aircon
from app.core.domain.models.device.enums.device_status import DeviceStatus
from app.core.domain.models.device.hub import Hub
from app.core.domain.models.device.node import Node
from app.core.ports.contracts.composite import AirconWithNodesView, HubWithNodesView


# runtime_checkable: 구조적 타이핑(덕 타이핑)이라 어댑터가 명시적 상속 없이도
# 이 계약을 만족하는지 isinstance로 런타임 검증 가능 — DI 배선 시 계약 위반 조기 발견용.
@runtime_checkable
class DeviceRepository(Protocol):
    # status: 도메인이 결정한 상태 전이(수신 = ONLINE)를 저장소가 반영만 하도록 넘겨받는다.
    def upsert_hub(
        self,
        mac_address: str,
        name: str,
        firmware_version: str,
        status: DeviceStatus,
    ) -> Hub: ...

    def upsert_node(
        self,
        hub_id: UUID,
        mac_address: str,
        node_type: str,
        firmware_version: str,
        status: DeviceStatus,
    ) -> Node:
        """hub_id 아래 노드를 mac_address 기준으로 멱등 생성/갱신한다.

        Raises:
            sqlalchemy.exc.IntegrityError: hub_id가 실제로 존재하는 허브를 가리키지
                않거나(FK), node_type이 'SENSOR_NODE'/'IR_NODE' 외의 값이면(CHECK)
                번역되지 않고 그대로 전파된다. 정상 경로에서는 호출측(도메인 서비스)이
                hub 존재를 먼저 확인하므로 hub_id 위반은 실질적으로 발생하지 않지만,
                node_type은 펌웨어 원시값을 그대로 흘려보낼 수 있어(SensorReport 참고)
                실제로 도달 가능하다.
        """
        ...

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
            AppException(DashboardErrorCode.DASHBOARD_AIRCON_NAME_TAKEN): 같은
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
            AppException(DashboardErrorCode.DASHBOARD_AIRCON_NAME_TAKEN): fields의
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

    def find_aircons_with_nodes(self, store_id: UUID) -> list[AirconWithNodesView]: ...

    def find_aircon_with_nodes(
        self,
        store_id: UUID,
        aircon_id: UUID,
    ) -> Optional[AirconWithNodesView]: ...

    def find_node(self, node_id: UUID) -> Optional[Node]: ...

    def find_node_by_aircon_and_type(
        self,
        aircon_id: UUID,
        node_type: str,
    ) -> Optional[Node]: ...

    # aircon_id=None 허용: 노드를 에어컨에서 '해제'(매핑 끊기)하는 의미까지 한 시그니처에 포함.
    def update_node_aircon(self, node_id: UUID, aircon_id: Optional[UUID]) -> None:
        """node_id의 aircon_id 매핑을 갱신(또는 None으로 해제)한다.

        Raises:
            sqlalchemy.exc.IntegrityError: aircon_id를 지정했는데 그 에어컨에 이미
                같은 node_type의 ONLINE/PROVISIONING 노드가 매핑돼 있으면 부분 유니크
                인덱스(uq_nodes_active_aircon_type) 위반으로 번역 없이 그대로 전파된다.
                존재하지 않는 aircon_id를 주는 경우도 FK 위반으로 동일하게 전파된다.
                정상 페어링 흐름은 같은 자리를 먼저 비우고 나서 매핑하므로 이 경로에
                닿지 않는다 — 그 순서를 지키지 않는 호출자에게만 일어난다.
        """
        ...

    # 반환 int = 영향받은 노드 수. 삭제·해제된 행 개수를 호출측이 감사/로그에 쓸 수 있게.
    def clear_nodes_by_aircon(self, aircon_id: UUID) -> int: ...

    def find_unassigned_nodes(self, store_id: UUID) -> list[Node]: ...

    def find_hub(self, store_id: UUID, hub_id: UUID) -> Optional[Hub]: ...

    # MAC로 조회: 허브가 스스로 등록/부팅할 때 아직 store에 안 묶인 상태를 식별하는 진입점.
    def find_hub_by_mac(self, mac_address: str) -> Optional[Hub]: ...

    def find_hub_by_id(self, hub_id: UUID) -> Optional[Hub]: ...

    def find_hubs_by_store(self, store_id: UUID) -> list[Hub]: ...

    def find_hub_with_nodes(
        self,
        store_id: UUID,
        hub_id: UUID,
    ) -> Optional[HubWithNodesView]: ...

    # store_id=None 허용: 허브를 매장에서 떼어내는 '등록 해제' 케이스 포함.
    def update_hub_store(self, hub_id: UUID, store_id: Optional[UUID]) -> None:
        """hub_id의 store_id 배정을 갱신(또는 None으로 해제)한다.

        Raises:
            sqlalchemy.exc.IntegrityError: store_id를 지정했는데 존재하지 않는
                매장을 가리키면 FK(fk_hubs_store_id_stores) 위반으로 번역 없이 그대로
                전파된다. 정상 등록 흐름(HubService.register)은 호출 전에 매장 존재를
                먼저 확인해 STORE_NOT_FOUND(404)로 승격시키므로 이 경로에 닿지 않는다.
                store_id=None(해제)이면 해당 없음.
        """
        ...

    def update_hub_name(self, hub_id: UUID, name: str) -> None: ...

    # 매장 미배정 허브 목록 — 프로비저닝 UI에서 "붙일 수 있는 허브" 후보 제공용.
    def find_unregistered_hubs(self) -> list[Hub]: ...

    def clear_nodes_aircon_by_hub(self, hub_id: UUID) -> int: ...
