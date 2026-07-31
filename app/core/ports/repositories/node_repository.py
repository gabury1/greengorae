"""노드(nodes) 영속화를 위한 저장소 포트(계약).

구 `DeviceRepository`(허브·노드·에어컨 20개 메서드)를 엔티티 단위로 가른 셋 중 하나다.
가른 이유: 표준 CRUD 슬롯(find/find_by/find_all/create/update/delete)은 엔티티당 한
세트라, 세 엔티티가 한 클래스에 있으면 이름이 충돌해 슬롯화 자체가 성립하지 않는다.
이 판은 **가르기만** 한다 — 이름·시그니처·SQL 은 그대로다.

`clear_nodes_aircon_by_hub` 가 여기 있는 이유(이름은 hub 인데 Node 포트다):
  ① SQL 이 nodes 단독이다 — `UPDATE nodes SET aircon_id=NULL WHERE nodes.hub_id=:id`.
     hub_id 는 nodes 의 평범한 컬럼이고 hubs 테이블은 문장에 등장하지 않는다(조인 아님).
  ② 짝이던 `clear_nodes_by_aircon` 과 같은 문장이고 WHERE 키만 달랐다. 자리를 고를 수
     있는 단독 문장이라면 nodes.aircon_id 쓰기를 한 포트에 모으는 쪽이 맞다.
  ③ 선례: DeleteAirconUsecase 도 "에어컨 삭제" 가 목적이지만 노드 해제는 NodeService
     경유로 돌렸다. 목적이 아니라 실제로 무엇을 쓰는지가 포트 귀속 기준이다.
그 대가로 HubService 가 HubRepository + NodeRepository 둘을 받는다 — unregister 가
실제로 nodes 를 쓰므로 정직한 비용이다.

**단, 자리를 고를 수 없는 문장은 예외다(2026-07-31).** 짝이던 `clear_nodes_by_aircon`
은 원자 `AirconRepository.decommission` 안으로 흡수돼 여기서 사라졌다 — 노드 해제와
aircons DELETE 가 다른 세션이면 그 틈에 페어링이 껴 FK(NO ACTION)가 DELETE 를 막는다.
"메서드 하나 = Session 하나" 라 원자성을 지키려면 한 포트 안에서 두 테이블을 써야 하고,
원자성이 컬럼 소유권보다 위다. ③의 선례도 그때 뒤집혔다. `clear_nodes_aircon_by_hub`
도 Hub 카드의 원자 `release` 가 착지하면 같은 이유로 옮겨간다.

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

    # 반환 int = 영향받은 노드 수. 삭제·해제된 행 개수를 호출측이 감사/로그에 쓸 수 있게.
    def clear_nodes_aircon_by_hub(self, hub_id: UUID) -> int: ...
