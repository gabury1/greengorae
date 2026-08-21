"""ports · View — 존 하나로는 답할 수 없는 조회 투영들.

둘이 산다. `ZoneWithAirconsView` 는 존 + 배정 에어컨이고, `ZoneWithModeView` 는 존 +
*"지금 무슨 모드로 도나"* 다. 한 파일에 두는 근거는 축이 같아서다 — 둘 다 `zones` 를
주어로 삼고 다른 표를 얹은 투영이라, 존의 조회 어휘를 찾는 사람이 한 곳만 보면 된다.

## 존과 그 존에 배정된 에어컨

존 하나로는 답할 수 없는 모양이다. 관계 방향이 반대라(`aircons.zone_id` 가 존을 가리킨다)
`Zone` 엔티티는 자기 에어컨 목록을 품지 않고, 품게 만들면 엔티티가 다른 테이블을 알게 된다
— 그래서 조합은 경계 계약인 여기서 한다(`AirconWithNodesView` 와 같은 자리·같은 근거).

- 도메인 엔티티(`Zone`·`Aircon`)를 그대로 품고 관계만 얹으며, 불변식을 새로 강제하지
  않는다(validator 0).
- **빈 존이 정상 상태다.** 존을 먼저 만들고 에어컨을 나중에 배정하는 것이 실제 순서라
  `aircons` 는 빈 리스트일 수 있다.
"""

from datetime import datetime
from typing import Optional
from uuid import UUID

from pydantic import BaseModel

from app.core.domain.models.device.aircon import Aircon
from app.core.domain.models.zone.enums.operation_mode import OperationMode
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


class ZoneWithModeView(BaseModel):
    """존 하나 + 그 존이 **지금** 도는 모드, 그리고 그것이 언제까지인가.

    존 목록 화면 한 줄이 이 모양이다 — *"홀 · 20:00 까지 수동"*. `ZoneWithAirconsView` 와
    달리 `Zone` 엔티티를 통째로 싣지 않고 이름만 든다: 모드 배지를 그리는 데 필요한 것이
    식별자와 이름뿐이고, 엔티티를 실으면 이 투영이 존의 상태·좌표까지 함께 옮기게 되어
    화면이 무엇을 근거로 그렸는지가 흐려진다.

    **모드는 컬럼이 아니라 판정이다.** `zone_operation_modes` 에 쌓인 지시 중 *"앞선 마지막
    살아 있는 것"* 이고, 그런 지시가 없으면 `AUTO` 다 — 그 기본값의 정본은
    `zone_mode_service.resolve_mode` 이며 이 투영을 세우는 구현이 같은 규칙을 쓴다.
    """

    zone_id: UUID
    zone_name: str

    # 그 존이 지금 도는 모드. 지시가 하나도 없는 존은 `AUTO` 다(행 0개가 정상 상태다).
    mode: OperationMode
    # 그 모드가 **언제부터** 인가. 지시가 없어 `AUTO` 인 존은 `None` 이다 — 시작점이 없는
    # 것이지 "아주 오래전부터" 가 아니다. 화면이 *"07:00 부터 수동"* 을 그리는 자리이고,
    # 여기에 임의의 시각을 지어 넣으면 사장님이 누르지 않은 시각이 화면에 뜬다.
    effective_at: Optional[datetime] = None
    # 그 존의 **다음 미래 지시**가 효력을 갖는 시각. 화면의 *"20:00 까지"* 가 이 값이다.
    # 예약이 없으면 `None` — *"해제할 때까지"* 이고, 그것이 기본이다(난방철처럼 이 시스템이
    # 할 일이 없는 계절 정지가 정상 운영의 일부다).
    #
    # NOTE **모드와 짝지어 읽는 값이지 모드에 매인 값이 아니다.** `AUTO` 인 존에도 미래
    # 지시가 있을 수 있고(*"내일 아침부터 수동"*) 그때도 이 칸이 찬다. 무엇을 그릴지는
    # 화면이 정한다 — 여기서 모드를 보고 접으면 그 판정이 투영 안에 숨는다.
    until: Optional[datetime] = None
