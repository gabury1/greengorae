"""전환점이 무슨 종류인가를 가르는 어휘.

`zone_schedules.kind` 컬럼이 담는 값의 정본이다. 지금까지는 `setpoint_c` 하나가 "값이
있으면 그 온도로 켠다, 없으면 끈다"를 암묵으로 겸해 말했다. 다음 판(S3)에서 규칙(`RULE`)이
들어오면 `setpoint_c IS NULL` 이 "끄기"와 "규칙 구간" 둘 다를 가리키게 되어 더는 그 값
하나로 못 가른다 — 이 칼럼이 그 구분을 명시로 세운다.

**이번 판(S1)엔 두 갈래뿐이다** — `SETPOINT`·`OFF`. `RULE` 은 규칙을 저장할 칼럼(`rule`
jsonb) 자체가 아직 없어 만들 수 없는 값이라 여기 안 둔다. 다음 판이 그 칼럼과 함께 이
값을 더한다.

**`ZoneSchedule.kind` 는 이 값을 지금은 `setpoint_c` 에서 계산해서 낸다** — 독립 필드가
아니다. 두 갈래뿐인 동안은 `setpoint_c is None` 과 `kind == OFF` 가 완전히 같은 말이라,
`kind` 를 따로 대입 가능한 필드로 두면 *"두 필드가 동시에 옳아야 하는"* 불변식이 하나
더 생기고, 그 불변식은 필드를 하나씩 순서대로 대입하는 기존 호출부(`SaveZoneScheduleUsecase`
의 `move_and_set` 등)에서 대입 하나만으로는 못 지킨다(정본은 `ZoneSchedule` 모듈
docstring). 계산값으로 두면 그 불변식 자체가 생기지 않는다 — `RULE` 이 서서
`setpoint_c IS NULL` 이 둘로 갈라지는 날, 그때는 계산으로 못 구하므로 독립 필드로 승격한다.

- 저장 제약과 짝이다 — `ck_zone_schedules_kind_value` (`orm/zone_schedule.py`)가 이 값을
  리터럴로 조립한다. 실제 DB 반영은 마이그레이션이 별도로 진다(그쪽은 그 시점 스냅샷
  리터럴이다 — `20260920_0001`).
"""

from enum import StrEnum


class ScheduleKind(StrEnum):
    SETPOINT = "SETPOINT"  # 그 온도로 켠다
    OFF = "OFF"  # 끈다
    # NOTE 다음 판(S3)에서 `RULE` 이 여기 추가된다 — 조건이 맡는다. `rule` jsonb 칼럼과
    # `ck_zone_schedules_kind_value` 갱신이 함께 온다.
