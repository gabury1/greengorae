"""노드(nodes) 영속화를 위한 저장소 포트(계약).

구 `DeviceRepository`(허브·노드·에어컨 20개 메서드)를 엔티티 단위로 가른 셋 중 하나다.
가른 이유: 표준 CRUD 슬롯(find/find_by/find_all/create/update/delete)은 엔티티당 한
세트라, 세 엔티티가 한 클래스에 있으면 이름이 충돌해 슬롯화 자체가 성립하지 않는다.
이 판은 **가르기만** 한다 — 이름·시그니처·SQL 은 그대로다.

**`nodes.aircon_id` 를 지우는 문장 둘이 여기서 사라졌다(2026-07-31).** 한때는 이 포트가
`clear_nodes_by_aircon`·`clear_nodes_aircon_by_hub` 를 함께 들었다 — SQL 이 nodes 단독
(`UPDATE nodes SET aircon_id=NULL WHERE …`)이고 hubs/aircons 는 문장에 등장하지 않으니,
컬럼 쓰기 소유권 기준으로 자리를 고르면 여기가 맞았다.

그 규칙은 **자리를 고를 수 있는 단독 문장**에 대한 것이었다. 둘 다 이제 자리를 고를 수
없다 — 각각 원자 `AirconRepository.decommission` 과 `HubRepository.release` 안으로
흡수됐다. 노드 해제와 부모 쪽 쓰기(aircons DELETE · hubs 소속 해제)가 다른 세션이면
그 틈에 페어링이 껴서, 전자는 FK(NO ACTION)가 DELETE 를 막고 후자는 "매장에서 떨어진
허브의 노드가 옛 매장 에어컨을 가리키는" 행을 남긴다. "메서드 하나 = Session 하나" 라
원자성을 지키려면 한 포트 안에서 두 테이블을 써야 하고, **원자성이 컬럼 소유권보다
위다.** 그래서 소유권은 "컬럼"이 아니라 "그 컬럼을 움직이는 생애주기 사건" 기준으로
다시 모였다.

부수 효과로 `HubService` 가 `NodeRepository` 를 안 받는다 — unregister 가 nodes 를
쓰던 유일한 이유가 `clear_nodes_aircon_by_hub` 였다.

⚠️ **그 흡수는 해제 쪽 분할만 없앴다.** 반대편 쓰기인 `update_node_aircon` 은 아직
`UPDATE nodes SET aircon_id=:a WHERE nodes.id=:n` 뿐이라 허브·매장 술어도 hubs 행 락도
없다. 그래서 위 "옛 매장 에어컨을 가리키는 행"은 페어링 검증 통과 직후 해제가 커밋되는
순서로 여전히 생길 수 있다(`HubRepository.release` docstring 에 재현 순서). 닫는 것은
이 포트의 몫이다 — 이 포트를 슬롯화할 때 함께 본다.

구현체는 PostgresNodeRepository(outbound 어댑터).
"""

from typing import Optional, Protocol, runtime_checkable
from uuid import UUID

from app.core.domain.models.device.enums.device_status import DeviceStatus
from app.core.domain.models.device.node import Node


# runtime_checkable: 구조적 타이핑(덕 타이핑)이라 어댑터가 명시적 상속 없이도
# 이 계약을 만족하는지 isinstance로 런타임 검증 가능 — DI 배선 시 계약 위반 조기 발견용.
@runtime_checkable
class NodeRepository(Protocol):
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

    def find_unassigned_nodes(self, store_id: UUID) -> list[Node]: ...
