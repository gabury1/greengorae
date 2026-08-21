"""ports · View — 존과 그 존에 배정된 에어컨을 한 덩어리로 내는 조회 투영.

존 하나로는 답할 수 없는 모양이다. 관계 방향이 반대라(`aircons.zone_id` 가 존을 가리킨다)
`Zone` 엔티티는 자기 에어컨 목록을 품지 않고, 품게 만들면 엔티티가 다른 테이블을 알게 된다
— 그래서 조합은 경계 계약인 여기서 한다(`AirconWithNodesView` 와 같은 자리·같은 근거).

- 도메인 엔티티(`Zone`·`Aircon`)를 그대로 품고 관계만 얹으며, 불변식을 새로 강제하지
  않는다(validator 0).
- **빈 존이 정상 상태다.** 존을 먼저 만들고 에어컨을 나중에 배정하는 것이 실제 순서라
  `aircons` 는 빈 리스트일 수 있다.
"""

from pydantic import BaseModel

from app.core.domain.models.device.aircon import Aircon
from app.core.domain.models.zone.zone import Zone


class ZoneWithAirconsView(BaseModel):
    """존 하나 + 거기 배정된 에어컨 전량.

    에어컨을 슬롯(센서/IR 같은)으로 접지 않고 목록 그대로 든다 — 존↔에어컨은 1:N 이고
    개수 상한이 없다(SOMA 12F 는 존마다 2대지만 그것은 그 매장의 사실이지 계약이 아니다).
    """

    zone: Zone
    # 배정 0대인 존도 유효 → 가변 기본값이지만 pydantic 이 인스턴스마다 새 리스트를 만들어
    # 공유 위험 없음(`HubWithNodesView.nodes` 와 같은 자리).
    aircons: list[Aircon] = []
