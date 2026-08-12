"""페어링 요청 한 건을 **타입으로** 말하는지 재는 그물.

전에는 `list[dict]` 였다 — 라우터가 타입 있는 DTO(`PairNodeItem`)를 받아 놓고
`{"node_type": …, "node_id": …}` 로 **되풀어서** 유즈케이스에 넘겼고, 그 dict 가 도메인
서비스(`pairing_service.validate_batch`)까지 그대로 갔다. 세 층이 같은 dict 를 공유하면
키 하나가 바뀔 때 어디가 깨지는지 아무도 모른다.

규약이 금지한 모양이다 — Usecase §2 *"전송 타입을 dict 로 바꿔 넘기는 것도 같은 위반이다.
`model_dump()` 로 풀면 타입만 사라지고 결합은 그대로다."*
"""

from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.core.domain.models.device.enums.node_type import NodeType
from app.core.domain.models.device.values.node_pairing import NodePairing


def test_노드_타입과_식별자를_함께_든다():
    node_id = uuid4()

    pairing = NodePairing(node_type=NodeType.SENSOR_NODE, node_id=node_id)

    assert (pairing.node_type, pairing.node_id) == (NodeType.SENSOR_NODE, node_id)


def test_닫힌_어휘_밖의_타입은_거절한다():
    # dict 였을 때는 아무 문자열이나 실려 도메인 서비스까지 갔다.
    with pytest.raises(ValidationError):
        NodePairing(node_type="MADE_UP", node_id=uuid4())


def test_문자열로_줘도_어휘로_읽는다():
    # 채널은 문자열을 준다 — 경계에서 어휘로 접어야 그 뒤로는 타입이 지킨다.
    pairing = NodePairing(node_type="IR_NODE", node_id=uuid4())

    assert pairing.node_type is NodeType.IR_NODE


def test_바꿀_수_없다():
    pairing = NodePairing(node_type=NodeType.SENSOR_NODE, node_id=uuid4())

    with pytest.raises(ValidationError):
        pairing.node_id = uuid4()
