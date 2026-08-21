"""피드백이 시간표를 고치기 전에 통과해야 하는 가드 셋.

손님의 *"덥다·춥다"* 는 그 구간(run)의 설정 온도를 ±1℃ 씩 **영구히** 민다. 되돌릴 길이 있어도
잘못 민 값은 그때까지 실제로 쏘이므로, 미는 순간에 재는 것이 여기 셋이다.

| 가드 | 무엇을 막나 |
|---|---|
| `ensure_within_hard_limit` | 극단값 — 계속 누르면 18℃ 아래·30℃ 위로 흘러간다 |
| `ensure_cooldown_passed` | 연타 — 에어컨이 반응하기도 전에 여러 칸이 밀린다 |
| `expandable_runs` | 확장이 번질 범위 — 승인 없이 다른 구간까지 밀리는 일 |

NOTE **일일 상한(*"오늘은 이미 한 번 누르셨어요"*)은 여기 없고, 만들지 않는다.** 오조작을 막는
세트의 본체는 되돌리기 1탭이고 상한은 *되돌리기 전까지 피해를 제한하는* 보조인데, 되돌리기가
살아 있으면 상한은 사장님을 막기만 한다. 1차 파일럿 불만 #4 가 *"눌러도 안 올라간다"* 였고,
그 다음 수순은 리모컨 직접 조작 → 재단언이 그것을 되돌림 → 안양 사고의 경로다. 게다가 이
가드는 이미 한 번 깨진 적이 있다 — 단위는 존인데 저장 키가 `node_id|date` 라 센서 5개짜리 존은
상한이 실질 5배였다. 오조작은 하드리밋(극단값) + 되돌리기(정정) + 쿨다운(연타)이 막고,
**±1℃ 가 대칭이라 반대로 눌러도 원위치**다.

- 상태 없음 — 포트를 주입받지 않으므로 클래스가 아니라 모듈 함수로 둔다
  (`zone_schedule_service`·`zone_mode_service`·`membership_rules_service` 가 같은 문장을
  적어 뒀다).
- **저장소를 안 만지고 시계를 안 부른다.** 이미 로드된 값과 `now` 를 받기만 한다 — 그래야
  가드를 DB 없이 재고, 부르는 경로가 여럿이어도 판정이 한 벌로 남는다.
- 실패는 `ValueError` 다 — `AppException` 을 던지지 않는다(근거의 정본은
  `domain/models/zone/schedule.py` 모듈 docstring). 하드리밋은 409, 쿨다운은 429 로 옮겨지는데
  그 번역은 채널 어휘를 아는 유즈케이스 몫이다.
"""

from datetime import datetime, time, timedelta
from math import ceil

from app.core.domain.models.zone.schedule import MAX_SETPOINT_C, MIN_SETPOINT_C, ZoneSchedule


# 같은 존을 다시 밀 수 있게 되기까지의 기다림. 10분인 근거는 사람이 아니라 기계 쪽이다 —
# 설정 온도를 1℃ 옮긴 결과가 실내에 나타나기 전에 다시 누르면 손님은 자기가 방금 민 것의
# 효과를 못 보고 또 민다. 프로덕션 원장의 연타가 전부 초 단위였고 그중 넷은 마이크로초까지
# 같아 사람 입력이 아니었다 — 그 원장은 값의 근거로 못 쓰고, 여기 값은 "체감보다 짧지 않게"
# 하나로 정해져 있다. 창구가 다른 값을 쥐고 있으면 그것을 넘기면 된다.
DEFAULT_FEEDBACK_COOLDOWN_SECONDS = 600


def ensure_within_hard_limit(setpoint_c: int) -> None:
    """밀고 난 값이 사람이 고를 수 있는 범위 안인지 본다.

    **미는 쪽이 부르는 자리다.** 피드백은 `현재값 ± 1℃` 를 계산하는데, 그 결과를 엔티티에
    앉히고 나서야 거절당하면 채널이 *"이미 가장 낮습니다"* 를 말할 수단이 없다(엔티티가
    내는 것은 필드 검증 실패라 어느 규칙에 걸렸는지가 어휘로 안 남는다). 앉히기 전에 여기서
    재면 창구가 어휘를 실어 거절한다.

    **범위 상수를 다시 적지 않는다** — `ZoneSchedule` 이 그 상수를 소유한다고 적어 뒀고,
    값을 넣는 채널이 셋(운영자 창구·이관·피드백)이라 여기서 숫자를 베끼면 규칙이 갈린다.

    Args:
        setpoint_c: 밀고 난 설정 온도. **끄기(`None`)를 받지 않는다** — 꺼진 구간은 밀 값이
            없으므로 그 판정은 여기 오기 전에 창구가 진다.
    Raises:
        ValueError: 18~30 밖이면.
    """
    if setpoint_c < MIN_SETPOINT_C or setpoint_c > MAX_SETPOINT_C:
        raise ValueError(
            f"설정 온도가 안전 범위 밖입니다: {setpoint_c}℃ (허용 {MIN_SETPOINT_C}~{MAX_SETPOINT_C}℃)"
        )


def ensure_cooldown_passed(
    last_applied_at: datetime | None,
    now: datetime,
    cooldown_seconds: int = DEFAULT_FEEDBACK_COOLDOWN_SECONDS,
) -> None:
    """직전에 시간표를 민 뒤로 충분히 기다렸는지 본다.

    **잰 적 없는 존은 통과한다**(`last_applied_at` 이 `None`) — 첫 피드백을 막을 이유가 없다.

    경계는 **같은 순간을 포함**한다: 정확히 쿨다운만큼 지난 순간은 통과다. 막는 쪽으로 한 칸
    밀면 *"10분 뒤에 다시"* 라고 안내해 놓고 그 10분째에 또 거절하게 된다.

    Args:
        last_applied_at: 이 존의 시간표를 **실제로 민** 마지막 시각. 누르기만 하고 아무것도
            안 바뀐 건은 여기 안 온다 — 그런 건까지 세면 거절이 다음 거절을 낳는다.
            tz-aware 여야 한다.
        now: 판정 시각. tz-aware 여야 한다 — naive 를 섞어 넘기면 비교에서 터진다.
        cooldown_seconds: 기다림. 기본값의 근거는 `DEFAULT_FEEDBACK_COOLDOWN_SECONDS`.
    Raises:
        ValueError: 아직 덜 기다렸으면. 남은 초를 메시지에 실어 채널이 그대로 안내하게 한다.
    """
    if last_applied_at is None:
        return
    elapsed = now - last_applied_at
    cooldown = timedelta(seconds=cooldown_seconds)
    if elapsed >= cooldown:
        return
    remaining = ceil((cooldown - elapsed).total_seconds())
    raise ValueError(f"아직 기다릴 시간이 남았습니다: {remaining}초 뒤에 다시 누를 수 있습니다")


def expandable_runs(
    schedules: list[ZoneSchedule],
    iso_weekday: int,
    at: time,
) -> list[ZoneSchedule]:
    """지금 구간과 **같은 값인 다른 구간들** — *"다른 시간대도 같이 바꿀까요"* 가 물을 대상.

    전환점 하나가 곧 구간이므로 여기서 내는 것은 전환점 목록이다. 지금 구간(그 요일에서 `at`
    보다 앞선 마지막 전환점) 자체는 빠진다 — 그것은 이미 피드백이 민 자리다.

    **찾는 범위는 넘긴 목록 그대로다. 요일로 좁히지 않는다.** 본죽 평일이 월~금 모두 `07:00 →
    23` 과 `16:00 → 23` 을 드는 모양이라, 같은 값이 한 요일 안에만 있다고 보면 확장이 실제로
    번져야 할 자리의 대부분을 못 찾는다. 하루치만 물어보고 싶은 창구는 하루치를 넘기면 된다 —
    범위를 여기서 박으면 그 선택을 창구가 못 한다.

    **꺼진 구간에서는 빈 목록이다.** 지금 값이 끄기(`None`)이거나 앞선 전환점이 아예 없으면
    밀 값이 없고, 같은 `None` 을 든 다른 전환점을 함께 집으면 *"안 켜는 시간대를 한꺼번에
    켜자"* 가 되어 사장님이 승인한 적 없는 일이 된다.

    **순서를 못박는다**(`(iso_weekday, at)` 오름차순) — 이 목록이 그대로 승인 화면에 뜨므로,
    부를 때마다 순서가 흔들리면 같은 물음이 매번 다르게 보인다.

    Args:
        schedules: 한 존의 전환점 목록. 요일이 섞여 있어도 되고 정렬돼 있지 않아도 된다.
        iso_weekday: 1=월 … 7=일. 지금 구간을 짚는 데만 쓴다.
        at: 판정할 시각. 이 시각과 같은 전환점은 지금 구간이다.
    Returns:
        같은 설정 온도를 든 다른 전환점들. 없거나 지금이 꺼진 구간이면 빈 목록.
    """
    current = _run_at(schedules, iso_weekday, at)
    if current is None or current.setpoint_c is None:
        return []
    others = [
        schedule
        for schedule in schedules
        if schedule.setpoint_c == current.setpoint_c
        and (schedule.iso_weekday, schedule.at) != (current.iso_weekday, current.at)
    ]
    return sorted(others, key=lambda schedule: (schedule.iso_weekday, schedule.at))


def _run_at(
    schedules: list[ZoneSchedule],
    iso_weekday: int,
    at: time,
) -> ZoneSchedule | None:
    """그 시각을 지배하는 전환점 — 그 요일에서 `at` 보다 앞선(같은 시각 포함) 마지막 것.

    NOTE 술어가 `zone_schedule_service.resolve_setpoint` 와 같다. 그쪽이 내는 것은 **값**이고
    여기서 필요한 것은 **좌표**라 그 슬롯을 그대로 못 쓴다 — 확장은 지금 구간을 결과에서
    빼야 하는데 값만으로는 어느 것이 지금 구간인지 못 짚는다. 그 파일이 좌표를 내는 슬롯을
    공개하는 날 이 helper 는 거기로 접힌다.
    """
    earlier = [s for s in schedules if s.iso_weekday == iso_weekday and s.at <= at]
    return max(earlier, key=lambda schedule: schedule.at, default=None)
