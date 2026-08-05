"""domain · Vo — 노드 한 대를 에어컨 슬롯에 붙여 달라는 요청 한 건."""

from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.core.domain.models.device.enums.node_type import NodeType


class NodePairing(BaseModel):
    """어느 노드를 어느 타입 슬롯에 붙일 것인가.

    2026-08-05 까지 이 자리는 `dict` 였다 — 라우터가 타입 있는 DTO 를 받아 놓고
    `{"node_type": …, "node_id": …}` 로 되풀어 넘겼고, 그 dict 가 도메인 서비스까지 그대로
    갔다. 키가 하나 바뀌면 세 층 중 어디가 깨지는지 알 수 없었고, 닫힌 어휘 밖 문자열도
    그대로 실렸다.

    `node_type` 이 슬롯을 가른다 — 에어컨 한 대는 타입별로 슬롯이 하나씩이라, 같은 타입이
    한 요청에 둘 오면 뒤엣것이 앞엣것을 밀어낸다. 그 판정은 `PairingService` 가 진다.
    """

    model_config = ConfigDict(frozen=True)

    node_type: NodeType  # 닫힌 어휘. 채널이 준 문자열은 여기서 어휘로 접힌다
    node_id: UUID
