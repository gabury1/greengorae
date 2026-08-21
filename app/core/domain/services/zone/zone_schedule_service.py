"""domain · Service — 전환점 목록에서 "그 시각의 설정" 을 읽는다.

어떤 판정을 소유하는가: 넷 다 `ZoneSchedule` 한 인스턴스로는 답이 안 나온다 — 같은 요일의
형제 전환점 전부를 함께 봐야 *"앞선 마지막"* 도 *"다음"* 도 *"겹치나"* 도 정해진다. 그래서
엔티티가 아니라 여기가 진다.

- 상태 없음 — 포트를 주입받지 않으므로 클래스가 아니라 모듈 함수로 둔다
  (`membership_rules_service` 가 같은 문장을 적어 뒀다).
- **저장소를 안 만지고 "지금 시각" 도 안 받는다.** 이미 로드된 목록과 (요일, 시각) 만 받는다
  (`store_schedule_service.resolve_schedule_state` 가 잡아 둔 형태) — 그래야 제어 판정을 DB
  없이 재고, 호출 경로가 여럿이어도 판정이 한 벌로 남는다.
- **시간대 변환이 여기 없다.** 이 레포에서 `ZoneInfo` 를 쓰는 파일은
  `store_schedule_service.py` 하나뿐이고 그 수를 늘리지 않는다. KST 로 접는 것은 `now` 를 쥔
  바깥의 일이고, 여기는 그 결과인 (요일, 시각) 만 받는다.
- 실패는 `ValueError` 다 — `AppException` 을 던지지 않는다(근거의 정본은
  `domain/models/zone/schedule.py` 모듈 docstring). 채널 어휘로 옮기는 것은 유즈케이스 몫이다.

**경계를 둘로 가른다** — `resolve_setpoint` 는 `at` 과 **같은 시각을 포함**하고(`at <= ?`),
`next_switch` 는 **포함하지 않는다**(`at > ?`). 갈라야 전환점 위에 정확히 선 시각이 둘 다에
잡히거나 둘 다에서 빠지지 않는다. 앞쪽 술어는 저장 질의(`... WHERE at <= ? ORDER BY at DESC
LIMIT 1`)와 같은 것이라, 나중에 판정을 SQL 로 내려도 답이 같다.

**같은 좌표가 둘 있으면 어느 것이 뽑히는지 정하지 않는다.** 그 상태를 막는 것은 저장 PK
(`pk_zone_schedules`)와 `validate_no_conflict` 이지 조회 함수가 아니다 — 여기서 임의로 하나를
고르면 겹침이 답을 내며 조용히 지나간다.
"""

from datetime import time

from app.core.domain.models.zone.schedule import ZoneSchedule


def resolve_setpoint(
    schedules: list[ZoneSchedule],
    iso_weekday: int,
    at: time,
) -> int | None:
    """그 요일 그 시각의 설정 온도. `None` 이면 끈 상태다.

    `at` 보다 앞선(같은 시각 포함) 마지막 전환점의 값을 그대로 낸다. **앞선 전환점이 아예
    없으면 `None`** — 각 요일은 00:00 에 꺼진 상태로 시작한다는 규칙이 여기 산다.

    **끄기와 미설정이 같은 답(`None`)으로 합쳐진다.** 제어가 쏘는 것은 어느 쪽이든 "끄기" 라
    여기서는 가를 필요가 없다. 둘을 갈라야 하는 자리는 따로 있고(빈 시간표 = 설정을 안 한
    것이라 제어를 시작하지 않는다), 그 판정은 목록이 비었는지로 창구가 진다.

    Args:
        schedules: 한 존의 전환점 목록. 다른 요일이 섞여 있어도 되고 정렬돼 있지 않아도 된다.
        iso_weekday: 1=월 … 7=일.
        at: 판정할 시각.
    Returns:
        설정 온도. 끈 상태(앞선 전환점이 없거나 그 값이 끄기)면 None.
    """
    switch = _last_switch_at_or_before(schedules, iso_weekday, at)
    return switch.setpoint_c if switch is not None else None


def run_of(
    schedules: list[ZoneSchedule],
    iso_weekday: int,
    at: time,
) -> ZoneSchedule | None:
    """그 시각을 지배하는 **전환점 자체** — 그 요일에서 `at` 보다 앞선(같은 시각 포함) 마지막 것.

    전환점 하나가 곧 다음 전환점까지의 구간이므로, 여기서 내는 것이 *"지금 도는 run"* 이다.
    `resolve_setpoint` 와 술어가 같고 내는 것만 다르다 — 저쪽은 **값**, 여기는 **좌표를 포함한
    전환점 전부**다. 값만으로는 그것이 어느 좌표의 것인지 못 짚어서, 그 run 을 고쳐야 하는
    자리(피드백이 미는 구간 · 확장이 빼야 하는 지금 구간)가 답을 못 쓴다.

    **앞선 전환점이 없으면 None** 이고 그것은 *"각 요일은 00:00 에 꺼진 상태로 시작한다"* 는
    규칙이다. `None` 과 *"찾았는데 그 값이 끄기(`setpoint_c is None`)"* 는 서로 다른 사실이라
    여기서 합치지 않는다 — 부르는 쪽이 둘을 같게 다루더라도 그 판단은 부르는 쪽 것이다.

    Args:
        schedules: 한 존의 전환점 목록. 다른 요일이 섞여 있어도 되고 정렬돼 있지 않아도 된다.
        iso_weekday: 1=월 … 7=일.
        at: 판정할 시각. 이 시각과 같은 전환점은 지금 구간이다.
    Returns:
        지금 구간을 여는 전환점. 앞선 것이 아예 없으면 None.
    """
    return _last_switch_at_or_before(schedules, iso_weekday, at)


def next_switch(
    schedules: list[ZoneSchedule],
    iso_weekday: int,
    at: time,
) -> ZoneSchedule | None:
    """그 요일에서 `at` **뒤에 오는 첫** 전환점. 그 뒤가 없으면 None.

    같은 시각의 전환점은 집지 않는다 — 그것은 이미 `resolve_setpoint` 가 답한 "지금" 이다.
    복귀 예약 프리셋이 이것을 쓴다(*"오늘 영업 끝까지"* 는 다음 끄기 전환점 시각이다).

    **값을 안 내고 전환점 자체를 낸다** — 호출부가 필요로 하는 것이 시각(`at`)일 때도 있고
    값(`setpoint_c`)일 때도 있어서다.

    Args:
        schedules: 한 존의 전환점 목록. 정렬돼 있지 않아도 된다.
        iso_weekday: 1=월 … 7=일.
        at: 기준 시각. 이 시각은 포함하지 않는다.
    Returns:
        다음 전환점. 그 요일에 뒤따르는 것이 없으면 None(자정을 넘겨 찾지 않는다).
    """
    later = [s for s in schedules if s.iso_weekday == iso_weekday and s.at > at]
    return min(later, key=lambda s: s.at, default=None)


def validate_no_conflict(schedules: list[ZoneSchedule]) -> None:
    """같은 좌표에 전환점이 둘 이상 있는지 본다 — 있으면 그 목록은 저장될 수 없다.

    좌표는 `(iso_weekday, at)` 다. `zone_id` 를 안 세는 것은 이 함수가 **한 존의 목록 한 벌**
    을 받기 때문이다 — 존이 섞인 목록을 넘기면 서로 다른 존의 같은 시각이 충돌로 잡힌다.

    저장 PK 가 같은 것을 막지만(`pk_zone_schedules`) 그쪽은 통짜 교체의 INSERT 중간에 터져
    무번역 500 이 된다. 받은 것을 저장 전에 여기서 먼저 재면 창구가 어휘를 실어 거절한다.

    Args:
        schedules: 한 존에 저장하려는 전환점 목록.
    Raises:
        ValueError: 같은 `(iso_weekday, at)` 이 둘 이상이면.
    """
    seen: set[tuple[int, time]] = set()
    duplicates: set[tuple[int, time]] = set()
    for schedule in schedules:
        coordinate = (schedule.iso_weekday, schedule.at)
        if coordinate in seen:
            duplicates.add(coordinate)
        seen.add(coordinate)
    if duplicates:
        listed = ", ".join(f"{weekday}요일 {at.isoformat()}" for weekday, at in sorted(duplicates))
        raise ValueError(f"같은 시각에 전환점이 둘 이상입니다: {listed}")


def _last_switch_at_or_before(
    schedules: list[ZoneSchedule],
    iso_weekday: int,
    at: time,
) -> ZoneSchedule | None:
    """그 요일에서 `at` 보다 앞선(같은 시각 포함) 마지막 전환점."""
    earlier = [s for s in schedules if s.iso_weekday == iso_weekday and s.at <= at]
    return max(earlier, key=lambda s: s.at, default=None)
