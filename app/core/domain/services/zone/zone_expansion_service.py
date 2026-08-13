"""domain · Service — 존 하나를 **명령이 실제로 나갈 자리**(IR 노드)로 편다.

이 판에서 제어 단위가 에어컨에서 공간(존)으로 옮겨졌지만, 명령이 물리적으로 나가는 자리는
여전히 노드 하나다. 그 사이는 두 홉이다:

    zones.id  ->  aircons.zone_id  ->  nodes.aircon_id (node_type = IR_NODE)

두 홉을 한 자리에 모아, 부르는 쪽이 그 경로를 자기 안에서 다시 짜지 않게 한다. 같은 매핑을
여러 곳이 손으로 재조립하면 필터 하나(접힌 존·비가동 에어컨)가 곧 갈린다.

**오늘 이 서비스를 부르는 곳은 0이다.** 그럼에도 여기 서는 근거는 둘이다 — 존이 제어
단위라는 것이 이 판의 목적이고(1B 목적 표 ②), 축 3(명령 예약식)이 예약된 존 하나를
발행 대상으로 펴는 데 정확히 이 매핑을 쓴다. 지금 세우면 그 매핑의 정본이 한 곳에 굳고,
축 3 은 필터 규칙을 다시 고르지 않는다.

**명령을 발행하지 않는다.** 여기서 나가는 것은 대상 목록뿐이고, 무엇을 어떤 페이로드로
쏘는지는 축 2·3 의 몫이다(`CommandService`·`DeviceCommand`). 발행까지 여기서 하면 이
서비스가 노드 조회와 MQTT 양쪽을 지게 되고, 대상 계산만 재고 싶은 자리가 사라진다.

**클래스인 이유는 포트를 주입받기 때문이다.** 함수 모듈이면 포트 둘을 호출마다 인자로
받아야 하고, 그러면 배선이 호출부마다 흩어진다(형제 도메인 서비스와 같은 모양).

주요 협력자
- `ZoneQueries`(조회 포트): 존 + 배정 에어컨 조인 투영(`ZoneWithAirconsView`). 존 엔티티
  하나로는 배정 목록을 못 얻는다 — 관계 방향이 반대라(`aircons.zone_id`) `Zone` 이 자기
  에어컨을 품지 않는다.
- `NodeRepository`(정본 포트): 매장 경계가 걸린 노드 목록. 노드는 조회 포트가 아니라 정본
  포트가 목록을 지는 갈래다(`HubService` 가 같은 포트를 같은 이유로 받는다).

**매장 경계가 두 번 걸린다.** 조회 포트가 존과 에어컨 양쪽에 매장 술어를 걸고
(`postgres_zone_queries`), 노드 목록은 `hubs` 조인으로 다시 그 매장에 갇힌다. 앞의 것이
언젠가 느슨해져도 남의 매장 노드로 명령이 새지 않는다 — 새는 방향이 IR 발행이라, 겹쳐
거는 값이 겹쳐 드는 비용보다 크다.
"""

from uuid import UUID

from app.core.domain.models.device.enums.node_type import NodeType
from app.core.domain.models.device.node import Node
from app.core.ports.queries.zone_queries import ZoneQueries
from app.core.ports.repositories.node_repository import NodeRepository


class ZoneExpansionService:
    def __init__(self, zone_queries: ZoneQueries, node_repository: NodeRepository):
        self.zone_queries = zone_queries
        self.node_repository = node_repository

    def expand_to_ir_nodes(self, store_id: UUID, zone_id: UUID) -> list[Node]:
        """존 하나에 명령을 펴려면 쏘아야 할 IR 노드 전량. 팰 것이 없으면 빈 목록이다.

        4단계:
          1. 존 + 배정 에어컨을 조회 포트에서 한 번에 받는다. 없거나 타 매장 것이면 `None`.
          2. 제어 대상만 남긴다 — 접힌 존(`ZoneStatus.is_controllable`)과 비가동 에어컨
             (`AirconStatus.is_operable`)을 뺀다.
          3. 그 매장의 IR 노드 전량을 **한 번** 당겨 `aircon_id` 로 묶는다.
          4. 남은 에어컨 순서대로 노드를 이어 붙인다.

        **빈 목록이 정상 결과다.** 존이 없는 것·타 매장 존·접힌 존·배정 0인 존·배정은
        있는데 IR 노드가 하나도 안 붙은 존이 전부 여기로 접힌다. 예외로 가르지 않는 이유는
        존 전용 에러코드가 서기 전 계약과 같다 — 부재를 값으로 말한다(`ZoneRepository`
        모듈 docstring). 그 다섯을 응답에서 갈라야 하는 화면이 생기면, 그때 갈리는 것은
        이 슬롯이 아니라 부르는 쪽이 함께 읽는 상세 투영이다.

        **에어컨당 노드가 하나라고 가정하지 않는다.** `uq_nodes_active_aircon_type` 은
        **부분** UNIQUE 라(`status in ('ONLINE','PROVISIONING')`) 같은 에어컨에 죽은 IR
        노드 행이 남아 있을 수 있다. 그래서 에어컨마다 1개가 아니라 걸린 만큼 편다 —
        1:1 로 접으면 어느 행이 이기는지가 조용한 규칙이 된다.

        **노드 상태로 거르지 않는다.** 오프라인 노드도 그대로 나온다 — "닿나"는 발행
        시점의 판정이고 그 어휘는 이미 저쪽에 있다(`CommandUnreachableReason`
        .IR_NODE_UNREACHABLE). 여기서 미리 빼면 같은 판정이 두 곳에 갈리고, 이 목록은
        표시 판정을 태운 값이라(`NodeRepository.find_all` 이 lazy 오프라인을 굽는다)
        발행 직전의 사실과도 어긋난다.

        Args:
            store_id: 매장 경계. 조회 포트와 노드 포트 양쪽에 그대로 내려간다.
            zone_id: 펼 존.

        Returns:
            IR 노드 목록. 순서는 **에어컨 생성순**(조회 투영의 정렬)이고, 한 에어컨 안에서는
            노드 생성순이다(`NodeRepository.find_all` 의 정렬). 어느 노드가 어느 에어컨
            것인지는 `Node.aircon_id` 가 들고 있어 따로 묶어 내지 않는다.
        """
        view = self.zone_queries.find_zone_with_aircons(store_id, zone_id)
        # 접힌 존은 매장이 그 공간을 단위로 안 쓰겠다고 말한 것이라, 소속 에어컨이 살아
        # 있어도 존 이름으로는 명령을 펴지 않는다(`ZoneStatus.is_controllable`).
        if view is None or not view.zone.status.is_controllable:
            return []

        target_aircon_ids = [aircon.id for aircon in view.aircons if aircon.status.is_operable]
        if not target_aircon_ids:
            # 노드 조회를 아예 발행하지 않는다 — 답이 이미 정해졌다.
            return []

        # N+1 회피: 에어컨마다 묻지 않고 그 매장의 IR 노드를 한 번에 당겨 파이썬에서 묶는다
        # (`postgres_zone_queries.find_zones_with_aircons` 와 같은 모양). 매장 경계는 이
        # 슬롯이 `hubs` 조인으로 건다.
        ir_nodes = self.node_repository.find_all(store_id=store_id, node_type=NodeType.IR_NODE)
        by_aircon: dict[UUID, list[Node]] = {}
        for node in ir_nodes:
            # 미배정 노드(`aircon_id IS NULL`)는 어느 에어컨에도 안 묶인다.
            if node.aircon_id is not None:
                by_aircon.setdefault(node.aircon_id, []).append(node)

        return [node for aircon_id in target_aircon_ids for node in by_aircon.get(aircon_id, [])]
