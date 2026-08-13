"""domain · Vo — 노드 한 대를 에어컨 슬롯에 붙여 달라는 요청 한 건."""

from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.core.domain.models.device.enums.node_type import NodeType


class NodePairing(BaseModel):
    """어느 노드를 어느 타입 슬롯에 붙일 것인가.

    이 자리를 `dict` 로 두면 키 하나가 바뀔 때 라우터·서비스 중 어디가 깨지는지 알 수 없고,
    닫힌 어휘 밖 문자열도 그대로 실린다. 타입으로 못박아 채널에서 도메인 서비스까지 한 모양으로
    간다.

    불변식은 타입이 전부 진다 — 어휘 밖 `node_type` 과 UUID 아닌 `node_id` 를 생성자가
    막는 것 외에 이 값이 스스로 거부하는 것은 없다. 같은 타입이 한 요청에 둘 오는 것을
    막는 것은 여기가 아니다(아래).

    `node_type` 이 슬롯을 가른다 — 에어컨 한 대는 타입별로 슬롯이 하나씩이라, 같은 타입이
    한 요청에 둘 오면 뒤엣것이 앞엣것을 밀어낸다. 그 판정은 `pairing_service` 가 진다.
    """

    model_config = ConfigDict(frozen=True)

    node_type: NodeType  # 닫힌 어휘. 채널이 준 문자열은 여기서 어휘로 접힌다
    node_id: UUID
