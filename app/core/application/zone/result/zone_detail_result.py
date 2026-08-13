"""application · Result — 존이 응용을 떠나 채널로 나가는 모양.

두 타입이 한 파일에 있다. `ZoneResult` 는 존 한 행(쓰기 응답), `ZoneDetailResult` 는 그것에
배정 에어컨을 얹은 것(읽기 응답)이다. **변경 이유가 같아서 함께 둔다** — 존 필드가 하나
늘면 둘 다 늘어야 하고, 가르면 한쪽만 고치는 사고가 난다(에어컨 갈래는 반대로 갈렸는데,
저쪽은 얹히는 것이 노드 *슬롯*이라 조합 자체가 따로 바뀐다).

엔티티·조회 뷰를 그대로 흘리지 않는 이유는 device 갈래와 같다 — 흘리면 도메인 필드가 곧
API 계약이 된다(격자 §2).
"""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.core.application.device.result.aircon_detail_result import AirconDetailResult
from app.core.domain.models.zone.enums.zone_status import ZoneStatus
from app.core.domain.models.zone.zone import Zone
from app.core.ports.contracts.zone import ZoneWithAirconsView


class ZoneResult(BaseModel):
    """존 한 행의 쓰기 응답(생성·수정).

    필드 이름이 외부 계약이다 — 대시보드가 이 모양을 그대로 읽고 wire 스냅샷이 바이트로
    박제한다.
    """

    # 응답 본문 그 자체다 — 라우터가 이 타입을 그대로 통과시킨다.
    model_config = ConfigDict(frozen=True)

    id: UUID  # 존 uuid7
    store_id: UUID  # 소속 매장. 존은 매장을 넘지 않는다
    name: str  # 매장이 부르는 말. 운영 중인 존끼리는 매장 안에서 유일하다
    status: ZoneStatus  # 제어 대상인가(`ACTIVE`)를 가르는 값
    created_at: datetime  # 생성 시각
    updated_at: datetime  # 마지막 수정 시각

    @classmethod
    def of(cls, zone: Zone) -> "ZoneResult":
        """엔티티에서 화면 모양으로 옮긴다 — 필요한 것만 골라서.

        조립을 결과 타입 자신이 갖는다. 생성·수정이 각자 나열하면 필드가 하나 늘 때 한
        곳만 고치는 사고가 난다.
        """
        return cls(
            id=zone.id,
            store_id=zone.store_id,
            name=zone.name,
            status=zone.status,
            created_at=zone.created_at,
            updated_at=zone.updated_at,
        )


class ZoneDetailResult(BaseModel):
    """존 하나와 거기 배정된 에어컨 전량.

    **빈 존이 정상 상태다** — 존을 먼저 만들고 에어컨을 나중에 배정하는 것이 실제 순서다.
    에어컨을 슬롯으로 접지 않고 목록 그대로 드는 것은 존↔에어컨이 1:N 이고 개수 상한이
    없어서다(조회 뷰 `ZoneWithAirconsView` 와 같은 계약).
    """

    model_config = ConfigDict(frozen=True)

    zone: ZoneResult  # 존 본체. 쓰기 응답과 같은 모양을 쓴다 — 화면이 두 벌을 안 배우게
    # 배정 0대인 존도 유효 → 가변 기본값이지만 pydantic 이 인스턴스마다 새 리스트를 만들어
    # 공유 위험이 없다(`AirconWithNodesResult.nodes` 와 같은 자리).
    aircons: list[AirconDetailResult] = []

    @classmethod
    def of(cls, view: ZoneWithAirconsView) -> "ZoneDetailResult":
        """조회 뷰에서 화면 모양으로 옮긴다 — 에어컨은 device 갈래의 결과 타입을 빌린다.

        존 화면이 에어컨을 자기 모양으로 다시 정의하면, 같은 에어컨이 어느 화면에서 왔는지에
        따라 다른 필드 집합으로 나간다.
        """
        return cls(
            zone=ZoneResult.of(view.zone),
            aircons=[AirconDetailResult.of(aircon) for aircon in view.aircons],
        )
