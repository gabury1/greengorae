"""domain · Service — 남긴 이력과 전환점 목록 사이를 **양쪽으로** 옮긴다.

읽기 쪽 형제(`zone_schedule_service`)가 *"이 시각의 설정은 몇 도인가"* 를 답한다면, 여기는
*"이 묶음이 앉기 전 시간표는 어떤 모양이었나"*(`switches_before`)와 *"이 저장이 무엇을
바꿨나"*(`switch_diffs`)를 답한다.

**이전 모양**을 두 창구가 쓴다.

| 부르는 곳 | 왜 이전 모양이 필요한가 |
|---|---|
| 되돌리기 | 그 이전 모양이 **곧 저장할 것**이다 |
| 확장 | *"같은 값이던 다른 구간"* 의 기준값이 밀리기 **전**의 값이다 |

확장이 그 함수를 쓰는 것이 요점이다. 피드백이 이미 민 뒤라 지금 목록에서 그 구간은 새 값을
들고 있고, 같이 밀 형제 구간들은 아직 옛 값이다 — 지금 목록 위에서 *"같은 값"* 을 물으면
형제가 하나도 안 잡힌다. 이전 모양 위에서 물어야 *"같은 값이던"* 이 성립한다.

**반대 방향(`switch_diffs`)이 한 파일에 있는 것도 요점이다.** 되짚기와 세우기는 같은 규칙을
양쪽 끝에서 읽는 짝이라(`CREATED` 를 세우는 잣대와 그것을 무르는 잣대), 갈라 두면 한쪽만
바뀌는 날 되돌리기가 자기가 남긴 이력을 제대로 못 되짚는다.

- **주입받을 포트가 없어 모듈 함수로 둔다.** 포트를 받아야 하면 생성자가 필요해 클래스가 된다
  (`ZoneService`·`HubService`). ⚠️ 포트는 상태가 아니라 협력자다 — 도메인 서비스가 포트를
  받아 조회·저장을 하는 것은 정상이고, 금지되는 것은 **포트 말고 호출 간에 남는 값**이다
  (`zone_schedule_service`·`zone_mode_service`·`feedback_guard_service` 가 같은 문장을
  적어 뒀다).
- **저장소를 안 만지고 "지금 시각" 도 안 받는다.** 이미 로드된 목록과 이력 묶음만 받는다.
  이력 행을 세워 주지도 않는다 — `switch_diffs` 가 내는 것은 판정이고, 그것을 `id`·
  `group_id`·까닭을 실은 행으로 옮기는 것은 창구다(`SwitchDiff` docstring).
- 실패를 안 낸다 — `ValueError` 조차 없다. 이력과 시간표가 어긋난 조합(예: 지워진 좌표를
  가리키는 `UPDATED`)도 답이 정해진다: 그 좌표에 `before_c` 를 다시 앉힌다. 되돌리기가
  **마지막 묶음만** 무르므로 그런 조합은 오늘 생기지 않고, 생겨도 이전 모양을 복원한다는
  뜻은 변하지 않는다.
"""

from datetime import time
from uuid import UUID

from pydantic import BaseModel, ConfigDict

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


class SwitchDiff(BaseModel):
    """바뀐 좌표 하나 — **아직 이력 행이 아니다.**

    이력 행이 지는 값 중 *"무엇이 어떻게 바뀌었나"* 만 든다. 나머지(`id`·`group_id`·
    `store_id`·`cause`·`actor_member_id`·`created_at`)를 안 드는 것이 이 타입의 선택이고,
    근거는 `ZoneScheduleChange` 에 팩토리가 없는 것과 같다: `group_id` 는 형제 행과
    **공유하는** 값이라 한 좌표의 판정이 정할 수 없고, 까닭과 누른 사람은 목록 둘을 대조해서
    나오는 사실이 아니라 **부른 창구가 아는 사실**이다. 그 값들을 여기서 받으면 이 판정이
    부르는 쪽마다 다른 인자를 물고 다니게 된다.

    요일·시각 범위를 다시 재지 않는다 — 여기 오는 좌표는 `ZoneSchedule` 이 이미 잰 값이다.
    """

    model_config = ConfigDict(frozen=True)

    iso_weekday: int  # 1=월 … 7=일
    at: time
    kind: ScheduleChangeKind
    before_c: int | None = None  # 없던 좌표(`CREATED`)면 비어 있다
    after_c: int | None = None  # 지워진 좌표(`DELETED`)면 비어 있다


def switch_diffs(before: list[ZoneSchedule], after: list[ZoneSchedule]) -> list[SwitchDiff]:
    """두 목록을 대조해 **이력이 될 것들**을 세운다. 좌표 오름차순으로 낸다.

    | 상태 | `kind` | `before_c` | `after_c` |
    |---|---|---|---|
    | 새 목록에만 있다 | `CREATED` | 비어 있다 | 새 값 |
    | 양쪽에 있고 값이 다르다 | `UPDATED` | 옛 값 | 새 값 |
    | 옛 목록에만 있다 | `DELETED` | 옛 값 | 비어 있다 |
    | 양쪽에 있고 값이 같다 | **행을 안 만든다** | | |

    **안 바뀐 좌표를 빼는 것이 이 함수의 요점이다.** 저장이 통짜 교체라(D6) 매 저장마다 여섯
    행이 다시 앉지만, 그중 사람이 실제로 건드린 것은 한둘이다. 앉은 행마다 이력을 남기면 저장
    한 번이 여섯 줄을 쌓아 추적 목록이 *"무엇이 바뀌었나"* 를 못 말하고, 되돌리기는 더 나쁘다 —
    안 바뀐 좌표까지 묶음에 들어가 무를 때 같은 값을 같은 값으로 되씌우는 일이 섞인다. 그
    묶음은 *"이 저장을 무른다"* 가 아니라 *"그때 화면에 있던 것 전부로 되돌린다"* 가 된다.

    **`setpoint_c is None`(끄기)과 좌표 부재(삭제)를 절대 합치지 않는다.** 끄기 전환점이
    그대로 서 있는 것은 `UPDATED`(`after_c` 가 빈 행)이고 전환점이 사라진 것은 `DELETED` 다 —
    둘은 그 시각 뒤 구간이 꺼지느냐 앞선 값이 이어지느냐로 갈리는 다른 사실이고, 어휘를 가른
    이유가 그것이다(`ScheduleChangeKind` docstring: *"`after_c IS NULL` 만으로는 끄기와
    삭제가 안 갈린다"*). 그래서 좌표의 있고 없음을 먼저 보고, 값 비교는 양쪽에 있을 때만 한다.

    Args:
        before: 저장 전 전환점 전부.
        after: 저장 뒤 전환점 전부. **빈 목록이면 옛 좌표 전부가 `DELETED` 다.**

    Returns:
        바뀐 좌표들, `(iso_weekday, at)` 오름차순. 형제 함수와 같은 규약이다.
        **바뀐 것이 없으면 빈 목록**이고, 그것을 이력 0행으로 옮길지는 부르는 쪽이 정한다.
    """
    old_by_coordinate = {(switch.iso_weekday, switch.at): switch for switch in before}
    new_by_coordinate = {(switch.iso_weekday, switch.at): switch for switch in after}

    diffs: list[SwitchDiff] = []
    # 합집합을 도는 것이 요점이다 — 새 목록만 돌면 지워진 좌표가, 옛 목록만 돌면 새로 선
    # 좌표가 이력에서 빠진다.
    for iso_weekday, at in sorted(old_by_coordinate.keys() | new_by_coordinate.keys()):
        old_switch = old_by_coordinate.get((iso_weekday, at))
        new_switch = new_by_coordinate.get((iso_weekday, at))
        # 좌표의 있고 없음을 **먼저** 본다 — 값 비교를 앞세우면 `None`(끄기)을 든 좌표가
        # 지워진 좌표와 같은 갈래로 접힌다(위 docstring).
        if new_switch is None:
            kind, before_c, after_c = ScheduleChangeKind.DELETED, old_switch.setpoint_c, None
        elif old_switch is None:
            kind, before_c, after_c = ScheduleChangeKind.CREATED, None, new_switch.setpoint_c
        elif old_switch.setpoint_c == new_switch.setpoint_c:
            continue  # 다시 앉았을 뿐 안 바뀐 좌표 — 이력이 아니다.
        else:
            kind = ScheduleChangeKind.UPDATED
            before_c, after_c = old_switch.setpoint_c, new_switch.setpoint_c
        diffs.append(
            SwitchDiff(iso_weekday=iso_weekday, at=at, kind=kind, before_c=before_c, after_c=after_c)
        )
    return diffs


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
