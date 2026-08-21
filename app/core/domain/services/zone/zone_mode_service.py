"""domain · Service — 모드 지시 목록에서 "지금 어느 모드인가" 를 읽는다.

`ZoneOperationMode` 한 행으로는 답이 안 나온다 — 형제 행 전부와 시각을 함께 봐야 *"앞선
마지막 살아 있는 지시"* 가 정해진다. 그래서 엔티티가 아니라 여기가 진다.

- **주입받을 포트가 없어 모듈 함수로 둔다.** 포트를 받아야 하면 생성자가 필요해 클래스가 된다
  (`ZoneService`·`HubService`). ⚠️ 포트는 상태가 아니라 협력자다 — 도메인 서비스가 포트를
  받아 조회·저장을 하는 것은 정상이고, 금지되는 것은 **포트 말고 호출 간에 남는 값**이다
  (`zone_schedule_service`·`membership_rules_service` 가 같은 문장을 적어 뒀다).
- **저장소를 안 만진다.** 이미 로드된 목록을 받는 형태라야 제어 판정을 DB 없이 재고, 호출
  경로가 여럿이어도 판정이 한 벌로 남는다.
- **`now` 는 받는다.** 형제 판정(`zone_schedule_service`)이 시각을 안 받는 것과 갈리는데,
  그쪽은 (요일, 시각) 좌표로 묻는 물음이고 이쪽은 행의 유효성 자체가 시각으로 정해지기
  때문이다. 시계를 부르지는 않는다 — 바깥이 쥔 `now` 를 받기만 한다.
- **시간대 변환이 여기 없다.** 이 축은 절대 시각(`timestamptz`)이라 접을 일이 아예 없다.
  요일·벽시계로 접는 것은 시간표 쪽 일이고, 이 레포에서 `ZoneInfo` 를 쓰는 파일은
  `store_schedule_service.py` 하나뿐이다.
- 실패로 나가는 길이 없다 — 목록이 비었든 전부 미래든 답이 `AUTO` 다(근거는 아래).
"""

from datetime import datetime

from app.core.domain.models.zone.enums.operation_mode import OperationMode
from app.core.domain.models.zone.operation_mode import ZoneOperationMode


def resolve_mode(rows: list[ZoneOperationMode], now: datetime) -> OperationMode:
    """그 존이 `now` 시점에 도는 모드.

    살아 있고(`cancelled_at` 이 없고) 이미 효력이 시작된(`effective_at <= now`) 행 중 **가장
    늦은** 것의 모드다. 그런 행이 하나도 없으면 `AUTO` — **아무 지시가 없는 존은 자동으로
    돈다**. 존이 태어나면 모드 행이 0개이므로 이 기본값이 없으면 창구마다 "행이 없을 때" 를
    따로 정하게 되고, 그러면 같은 존이 경로마다 다른 모드로 보인다.

    술어 둘이 저장 질의와 같은 것이라(`... WHERE effective_at <= now() AND cancelled_at IS
    NULL ORDER BY effective_at DESC LIMIT 1`) 나중에 이 판정을 SQL 로 내려도 답이 같다.
    경계는 **같은 순간을 포함**한다(`<=`) — 5분 틱이 정각에 도는 물건이라 예약 시각이 늘
    경계에 서고, 여기서 한 칸 밀리면 복귀가 한 틱 늦는다.

    **같은 `effective_at` 이 둘 있으면 어느 것이 뽑히는지 정하지 않는다** — 저장 질의도
    그렇고, 여기서 임의로 하나를 고르면 그 상태가 답을 내며 조용히 지나간다. 그 상태를 막는
    것은 창구다(새 예약은 살아 있는 미래 행을 먼저 취소한다).

    Args:
        rows: **한 존의** 모드 지시 목록. 취소된 행·미래 행이 섞여 있어도 되고 정렬돼 있지
            않아도 된다. 여러 존이 섞인 목록을 넘기면 남의 존 지시가 답에 섞인다.
        now: 판정 시각. tz-aware 여야 한다 — 행의 시각도 aware 라(`ZoneOperationMode`)
            naive 를 넘기면 비교에서 터진다.
    Returns:
        그 시점의 운영 모드. 앞선 살아 있는 지시가 없으면 `OperationMode.AUTO`.
    """
    effective = [row for row in rows if row.cancelled_at is None and row.effective_at <= now]
    latest = max(effective, key=lambda row: row.effective_at, default=None)
    return latest.mode if latest is not None else OperationMode.AUTO
