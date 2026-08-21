"""domain · Service — 남긴 이력을 되짚어 **그 변경 이전의 전환점 목록**을 세운다.

읽기 쪽 형제(`zone_schedule_service`)가 *"이 시각의 설정은 몇 도인가"* 를 답한다면, 여기는
*"이 묶음이 앉기 전 시간표는 어떤 모양이었나"* 를 답한다. 그 답을 두 창구가 쓴다.

| 부르는 곳 | 왜 이전 모양이 필요한가 |
|---|---|
| 되돌리기 | 그 이전 모양이 **곧 저장할 것**이다 |
| 확장 | *"같은 값이던 다른 구간"* 의 기준값이 밀리기 **전**의 값이다 |

확장이 이 함수를 쓰는 것이 요점이다. 피드백이 이미 민 뒤라 지금 목록에서 그 구간은 새 값을
들고 있고, 같이 밀 형제 구간들은 아직 옛 값이다 — 지금 목록 위에서 *"같은 값"* 을 물으면
형제가 하나도 안 잡힌다. 이전 모양 위에서 물어야 *"같은 값이던"* 이 성립한다.

- **주입받을 포트가 없어 모듈 함수로 둔다.** 포트를 받아야 하면 생성자가 필요해 클래스가 된다
  (`ZoneService`·`HubService`). ⚠️ 포트는 상태가 아니라 협력자다 — 도메인 서비스가 포트를
  받아 조회·저장을 하는 것은 정상이고, 금지되는 것은 **포트 말고 호출 간에 남는 값**이다
  (`zone_schedule_service`·`zone_mode_service`·`feedback_guard_service` 가 같은 문장을
  적어 뒀다).
- **저장소를 안 만지고 "지금 시각" 도 안 받는다.** 이미 로드된 목록과 이력 묶음만 받는다.
- 실패를 안 낸다 — `ValueError` 조차 없다. 이력과 시간표가 어긋난 조합(예: 지워진 좌표를
  가리키는 `UPDATED`)도 답이 정해진다: 그 좌표에 `before_c` 를 다시 앉힌다. 되돌리기가
  **마지막 묶음만** 무르므로 그런 조합은 오늘 생기지 않고, 생겨도 이전 모양을 복원한다는
  뜻은 변하지 않는다.
"""

from uuid import UUID

from app.core.domain.models.zone.enums.schedule_change_kind import ScheduleChangeKind
from app.core.domain.models.zone.schedule import ZoneSchedule
from app.core.domain.models.zone.schedule_change import ZoneScheduleChange


def switches_before(
    zone_id: UUID,
    schedules: list[ZoneSchedule],
    changes: list[ZoneScheduleChange],
) -> list[ZoneSchedule]:
    """그 묶음이 앉기 **전** 의 전환점 목록. 좌표 오름차순으로 낸다.

    `kind` 셋이 각각 다른 되짚기다 — 그 어휘가 있는 이유가 이것이다(`ScheduleChangeKind`
    docstring: *"`after_c IS NULL` 만으로는 끄기와 삭제가 안 갈린다"*).

    | `kind` | 되짚기 |
    |---|---|
    | `CREATED` | 그 좌표를 **뺀다** — 없던 자리에 선 것이니 이전 모양에는 없었다 |
    | `UPDATED` | 그 좌표를 `before_c` 로 되돌린다 |
    | `DELETED` | 그 좌표를 `before_c` 로 **되세운다** |

    `UPDATED` 와 `DELETED` 가 같은 대입인 것은 우연이 아니다: 둘 다 *"이전 모양에는 이
    좌표에 `before_c` 가 있었다"* 는 같은 사실을 말한다. 갈리는 것은 지금 목록에 그 좌표가
    있느냐뿐이고, 그 갈림은 사전 대입 하나로 흡수된다.

    **`zone_id` 를 인자로 받는다.** 이력 행이 든 `zone_id` 를 읽지 않는 것은 그 칸이 비어
    있을 수 있어서다 — 존이 지워지면 귀속이 풀린다(`ZoneScheduleChange` docstring). 목록에서
    꺼내 쓰지도 않는다: 빈 시간표에 `DELETED` 를 되짚는 경로가 그때 꺼낼 것을 못 찾는다.

    Args:
        zone_id: 세울 전환점의 존 축. 되세우는 좌표가 이 존 아래로 앉는다.
        schedules: 지금 저장돼 있는 전환점 전부.
        changes: 되짚을 이력 묶음. 같은 좌표가 둘 이상 오면 뒤에 온 것이 이긴다 —
            한 묶음 안에 같은 좌표가 둘일 수 없으므로(한 저장이 한 좌표를 한 번 바꾼다)
            그 순서는 오늘 뜻을 갖지 않는다.

    Returns:
        이전 모양의 전환점 목록, `(iso_weekday, at)` 오름차순.
    """
    by_coordinate = {(schedule.iso_weekday, schedule.at): schedule for schedule in schedules}
    for change in changes:
        coordinate = (change.iso_weekday, change.at)
        if change.kind is ScheduleChangeKind.CREATED:
            by_coordinate.pop(coordinate, None)
            continue
        by_coordinate[coordinate] = ZoneSchedule(
            zone_id=zone_id,
            iso_weekday=change.iso_weekday,
            at=change.at,
            setpoint_c=change.before_c,
        )
    return sorted(by_coordinate.values(), key=lambda schedule: (schedule.iso_weekday, schedule.at))


def undoing_kind(kind: ScheduleChangeKind) -> ScheduleChangeKind:
    """그 변경을 무를 때 **새로 남길 이력의 `kind`** — 생성↔삭제가 뒤집히고 수정은 그대로다.

    되돌리기는 원본 행을 고치지 않고 `REVERT` 행을 새로 쌓는데(어휘 docstring: *"무른 것을
    지우지 않는다"*), 그 새 행의 `kind` 는 **되돌리는 동작 자체**를 말해야 한다 — 원본의
    `kind` 를 그대로 베끼면 지운 것을 되세운 이력이 `DELETED` 로 남아 추적 목록이 거꾸로
    읽힌다.

    `before_c`/`after_c` 는 이 함수가 안 다룬다 — 셋 다 그냥 맞바꾸면 되기 때문이다
    (`CREATED` 는 `before_c` 가 비어 있고 `DELETED` 는 `after_c` 가 비어 있어, 맞바꾸면
    각각 `DELETED`·`CREATED` 의 모양이 그대로 나온다). 그 대칭이 성립하지 않는 날에만
    여기 값 갈래가 는다.
    """
    if kind is ScheduleChangeKind.CREATED:
        return ScheduleChangeKind.DELETED
    if kind is ScheduleChangeKind.DELETED:
        return ScheduleChangeKind.CREATED
    return ScheduleChangeKind.UPDATED
