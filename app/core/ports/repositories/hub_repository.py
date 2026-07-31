"""허브(hubs) 영속화를 위한 저장소 포트(계약).

구 `DeviceRepository`(허브·노드·에어컨 20개 메서드)를 엔티티 단위로 가른 셋 중 하나다.
가른 이유: 표준 CRUD 슬롯(find/find_by/find_all/create/update/delete)은 엔티티당 한
세트라, 세 엔티티가 한 클래스에 있으면 이름이 충돌해 슬롯화 자체가 성립하지 않는다.
이 판은 **가르기만** 한다 — 이름·시그니처·SQL 은 그대로다.

구현체는 PostgresHubRepository(outbound 어댑터).
"""

from typing import Optional, Protocol, runtime_checkable
from uuid import UUID

from app.core.domain.models.device.enums.device_status import DeviceStatus
from app.core.domain.models.device.hub import Hub


# runtime_checkable: 구조적 타이핑(덕 타이핑)이라 어댑터가 명시적 상속 없이도
# 이 계약을 만족하는지 isinstance로 런타임 검증 가능 — DI 배선 시 계약 위반 조기 발견용.
@runtime_checkable
class HubRepository(Protocol):
    # status: 도메인이 결정한 상태 전이(수신 = ONLINE)를 저장소가 반영만 하도록 넘겨받는다.
    def upsert_hub(
        self,
        mac_address: str,
        name: str,
        firmware_version: str,
        status: DeviceStatus,
    ) -> Hub: ...

    def find_hub(self, store_id: UUID, hub_id: UUID) -> Optional[Hub]: ...

    # MAC로 조회: 허브가 스스로 등록/부팅할 때 아직 store에 안 묶인 상태를 식별하는 진입점.
    def find_hub_by_mac(self, mac_address: str) -> Optional[Hub]: ...

    def find_hub_by_id(self, hub_id: UUID) -> Optional[Hub]: ...

    def find_hubs_by_store(self, store_id: UUID) -> list[Hub]: ...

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
