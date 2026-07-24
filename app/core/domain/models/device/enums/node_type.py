"""노드 종류 enum.

협력자: 순수 데이터 값객체와 그에 붙은 도메인 규칙. Application 유스케이스·Outbound 어댑터(리포지토리)와
        인바운드 어댑터(MQTT 수신)가 이 타입을 생성·조회·전달하는 공용 계약으로 소비한다. 방향은 항상 바깥→안.
"""

from enum import StrEnum


class NodeType(StrEnum):
    """노드 종류 값객체. 값은 DB CHECK 제약(ck_nodes_node_type)과 1:1 —
    센서/IR '슬롯' 규칙이 문자열 리터럴로 저장소·유스케이스에 흩어지지 않게
    여기 한 곳에 못박는다. str 하위형이라 기존 raw str 소비자와 그대로 호환된다.
    """

    SENSOR_NODE = "SENSOR_NODE"
    IR_NODE = "IR_NODE"
