# ══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Domain · Model   [폴더: domain/models]
# 왜 이 레이어인가: 에어컨/허브 같은 개별 엔티티를 한 덩어리로 묶은 '조합 값객체'만 정의한다.
#   메서드·비즈니스 규칙·I/O 없이 순수 데이터 형상(어떤 노드가 이 에어컨의 센서/IR인지, 허브가 거느린 노드 목록)만 표현.
#   프레임워크를 갈아끼워도 안 바뀌는 사업 개념의 핵이라 Domain·Model이다.
# 의존 규칙: domain은 안쪽 끝 — 같은 domain(device 모델) 외엔 application·adapters·인프라를 절대 import 안 함.
# 경계 점검: ✅ import는 domain.models.device(Aircon/Hub/Node)뿐이라 방향 위반 없음.
#   (pydantic BaseModel 의존은 있으나 검증·직렬화용 순수 데이터 선언 도구로만 쓰여 인프라 유출은 아님 — 도메인 전반의 관례.)
# ═══════════════════════════════════════════════════════
"""에어컨·허브 도메인 엔티티를 조합한 값객체 모음.

핵심 책임:
- AirconWithNodes: 한 에어컨과 그에 매핑된 센서 노드/IR 노드를 한 뷰로 묶는다(둘 다 미배정 가능 → Optional).
- HubWithNodes: 한 허브와 그 밑에 붙은 노드 목록을 묶는다(노드 없을 수 있음 → 기본 빈 리스트).
주요 협력자: domain.models.device의 Aircon·Hub·Node 엔티티. 애플리케이션/어댑터가 조회 결과를 담아 나르는 운반 형상.
"""

from pydantic import BaseModel
from typing import Iterable, Optional
from app.core.domain.models.device import Aircon, Hub, Node, NodeType


class AirconWithNodes(BaseModel):
    aircon: Aircon
    # 센서/IR 노드는 아직 매핑 안 됐을 수 있어 Optional — 미배정 에어컨도 표현 가능해야 함
    sensor_node: Optional[Node] = None
    ir_node: Optional[Node] = None

    @classmethod
    def from_nodes(cls, aircon: Aircon, nodes: Iterable[Node]) -> "AirconWithNodes":
        """에어컨의 노드 목록을 '센서 0/1 + IR 0/1' 슬롯 구조로 조립한다.

        node_type→슬롯 매핑 규칙을 도메인 한 곳에 고정 — 저장소 조립부
        (find_aircon(s)_with_nodes)에 "SENSOR_NODE"/"IR_NODE" 리터럴이 흩어지지
        않게 한다. 같은 타입이 여럿이면 뒤 노드가 슬롯을 차지한다(기존 저장소
        dict 조립의 last-wins 동작 보존).
        """
        by_type: dict[NodeType, Node] = {node.node_type: node for node in nodes}
        return cls(
            aircon=aircon,
            sensor_node=by_type.get(NodeType.SENSOR_NODE),
            ir_node=by_type.get(NodeType.IR_NODE),
        )


class HubWithNodes(BaseModel):
    hub: Hub
    # 노드 0개인 허브도 유효 → 가변 기본값이지만 pydantic이 인스턴스마다 새 리스트를 만들어 공유 위험 없음
    nodes: list[Node] = []
