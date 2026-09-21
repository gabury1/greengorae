"""domain · Entity — 존 시간표의 전환점 하나.

*"이 요일 이 시각부터 몇 도"* 하나를 담는다. 하루를 30분 격자로 잘라 모든 칸에 값을 채우지
않고 **값이 바뀌는 지점만** 적는다 — 격자에는 `06:50` 이 없어서 사장님이 말한 시각이 저장
형태 때문에 조용히 반올림됐고, *"말한 값을 그대로 쏜다"* 는 이 시스템의 전제가 거기서 깨졌다.
전환점 하나가 곧 다음 전환점까지의 구간이다.

**자연키가 식별자다** — `(zone_id, iso_weekday, at)` 이 그대로 PK 이고 채번 `id` 가 없다.
`Device` 가 같은 모양이고(그쪽은 MAC), 그 파일이 *"PK 가 자연키라 채번이 없다"* 고 적어 뒀다.
만들 식별자가 없으므로 이 레포의 다른 엔티티가 가진 `provision()` 류 팩토리도 여기엔 없다 —
없는 것이 누락이 아니라 결정이다. 근거는 둘이다: 이 전환점을 가리키는 FK 가 없고(이력은
좌표를 FK 가 아니라 값으로 복사한다), 좌표 자체가 그 존 안에서 유일해 채번이 더할 것이 없다.

**전환점은 세 종류다**(`kind`) — `SETPOINT`(그 온도로 켠다) · `OFF`(끈다) · `RULE`(조건이
맡는다, S3). 셋은 같은 급(동위)이고 한 시각에는 하나만 존재한다. `setpoint_c`·`rule` 은
그 종류에 따라 완전 배타적이다: `SETPOINT` 면 `setpoint_c` 만, `RULE` 이면 `rule` 만, `OFF`
는 둘 다 없다.

**요일 경계가 데이터로 서 있다**(2026-09-16 은수 결정). 존 하나는 7요일 각각에 `00:00`
전환점을 반드시 하나씩 갖는다 — 존을 열 때 함께 서고(`CreateZoneUsecase`), 지우는 편집은
창구가 거절한다(`SaveZoneScheduleUsecase`). 그 칸의 값이 그 요일이 어떤 상태로 시작하는지를
말하므로, 자정을 넘기는 표현이 없어도 **24시간 영업 매장은 이레의 `00:00` 을 전부 켜기로
두어 담는다**.

**경계를 규칙이 아니라 데이터로 세우는 이유.** *"앞선 전환점이 없는 시각은 끄기"* 를
판정으로만 두면 그 답이 어디에도 안 적혀 있다 — 5분 틱이 매 틱 값을 재단언하는 지금,
전날 20:00 켜기가 마지막인 존은 자정을 넘기는 첫 틱부터 그날 첫 전환점까지 5분마다 끄기를
받는다. 그 판정은 `ZoneScheduleService.run_of` 안에 남아 있지만 이제 **데이터가 못 미친 존을
받는 안전한 기본값**이고, 정상 상태에서는 닿지 않는다 — 거기 닿은 존은 5분 틱이 관측 로그로
낸다(`DispatchZoneScheduleUsecase`).

**이 타입은 `AppException` 을 던지지 않는다** — `Zone` 과 같은 자리·같은 근거다. 값 규칙은
`ValueError` 로 세우고, 그것을 채널 어휘로 옮기는 것은 유즈케이스 몫이다.

- 불변식을 필드가 진다: `iso_weekday` 가 1~7 일 것 · `at` 이 `datetime.time` 일 것 ·
  `setpoint_c` 가 `None` 이거나 안전 범위 안일 것 · `memo` 가 `None` 이거나 상한 안일 것.
  `kind`·`setpoint_c`·`rule` 세 칸의 **관계**는 모델 검증자(아래 `validate_kind_shape`)가 진다.
- **값 상수(요일 범위 · 메모 길이)를 이 파일이 소유한다** — 판정과 같은 자리에 있어야 둘이 안
  갈린다(`TemperatureRange` 가 같은 이유로 같은 모양이다). 값을 넣는 채널이 넷이라(운영자
  창구 · 점주 창구 · 이관 · 피드백) 상한을 DTO 에 두면 규칙이 채널 수만큼 갈린다.
  **설정 온도 범위(`MIN/MAX_SETPOINT_C`)만 예외다** — 정본이 `values/rule.py`
  (`MIN/MAX_RULE_SETPOINT_C`)로 옮겨졌고, 여기 이름은 그 값을 가져다 쓰는 별칭이다(근거는
  아래 상수 선언 옆 주석과 `values/rule.py` 모듈 docstring — 순환 없이 단방향으로 문다).

## `kind` — 계산 속성에서 독립 필드로(S3 전환)

S1 은 `kind` 를 계산 속성으로 뒀다 — 그때 어휘가 `SETPOINT`·`OFF` 둘뿐이라 `setpoint_c` 의
널 여부 하나로 완전히 가려졌다. `RULE` 이 서면 그 계산이 깨진다 — `RULE` 도 `setpoint_c`
가 `None` 이라 `OFF` 와 구분이 안 된다. 그래서 `kind` 가 이제 **독립 필드**다.

**이 모델이 `frozen=True` 인 이유가 바로 이 승격이다.** (이 레포에서 `frozen=True` 인
유일한 엔티티다 — 나머지 엔티티는 전부 `validate_assignment=True` 로 대입 시 재검증한다.
형제 엔티티를 보고 이 타입도 필드 대입이 될 것으로 짐작하지 않도록 여기 적어 둔다.) `validate_assignment` 를 켠 모델에서
`model_validator(mode="after")` 는 대입을 **먼저 저장하고** 나서 돌아, 거절해도 방금 대입한
값이 인스턴스에 남는다 — `kind`·`setpoint_c`·`rule` 을 각각 딴 필드로 두고 셋의 짝을 그
검증자로 재면, 필드를 하나씩 순서대로 대입하는 호출부(`SaveZoneScheduleUsecase.move_and_set`
류)가 "셋 다 옳아지기 전" 중간 상태에서 거절당하고, 그 거절 뒤에도 어긋난 값은 그대로
남는다 — 막으려던 바로 그 불변식이 검증기 자체 때문에 깨진다.

`frozen=True` 는 그 통로 자체를 없앤다. 대입이 아예 안 되므로 **바뀐 값은 늘 새 인스턴스로
갈아 끼운다** — 생성자(또는 `of_value` 팩토리)가 한 번에 검증을 통과하거나, 통과 못 하면
그 인스턴스 자체가 존재하지 않는다(예외가 나가고 아무 것도 안 남는다). 필드를 하나씩
순서대로 대입하던 호출부들(`SaveZoneScheduleUsecase.move_and_set` ·
`CreateFeedbackUsecase._apply_adjust` 의 `press`·`follow` · `ExpandFeedbackUsecase._apply_expand`
의 `expand`)이 전부 이 방식으로 바뀌었다 — 콜백이 `schedule.setpoint_c = ...` 대신 새
`ZoneSchedule` 을 만들어 반환하고, 저장소·도메인서비스의 `mutate` 콜백 계약도 "제자리에서
고친다" 에서 "새 인스턴스로 갈아 끼운다"(`Callable[[ZoneSchedule], ZoneSchedule]`)로 함께
바뀌었다.
"""

from __future__ import annotations

from datetime import time
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core.domain.models.zone.enums.schedule_kind import ScheduleKind
from app.core.domain.models.zone.values.rule import (
    MAX_RULE_SETPOINT_C,
    MIN_RULE_SETPOINT_C,
    ZoneScheduleRule,
)

# 사장님이 고를 수 있는 설정 온도의 아래·위. `control_policies` 의 안전 한계
# (`MIN/MAX_SAFE_TARGET_TEMP_C` = 16~30)와는 다른 값이고 합치지 않는다 — 저쪽은 자동제어가
# 겨눌 수 있는 물리 한계고, 이쪽은 사람이 예약으로 적는 값의 상식 범위다.
#
# 정본은 `values/rule.py` 의 `MIN/MAX_RULE_SETPOINT_C` 다 — 여기서는 별칭만 든다.
# `ZoneScheduleRule.rules[].setpoint_c` 와 이 필드가 재는 것이 같은 개념(사람이 고르는
# 온도의 상식 범위)이라, 리터럴을 두 자리에 다시 적으면 하나만 바뀌는 사고가 난다.
# 이 파일이 이미 `values/rule.py` 를 import 하므로(`ZoneScheduleRule` 을 필드로 문다)
# 방향을 뒤집어 저 파일이 상수를 내고 여기가 받아도 순환이 없다.
MIN_SETPOINT_C = MIN_RULE_SETPOINT_C
MAX_SETPOINT_C = MAX_RULE_SETPOINT_C

# 메모 한 칸의 글자 상한. 범위 상수와 **같은 자리에 둔다** — 메모를 적는 채널이 둘이라
# (운영자 창구 · 점주 창구) 상한을 DTO 에 두면 같은 규칙이 채널 수만큼 갈린다. 200 자는
# 온도 바꾸기 시트의 메모 칸이 접히지 않고 보여 주는 분량이다(*"점심 손님 몰릴 때라 1도
# 낮춤"* 같은 한두 문장). 늘리거나 줄이는 날 고치는 자리는 이 상수 하나이고, 저장 CHECK
# (`ck_zone_schedules_memo_length`)가 그 값에서 조립된다.
MAX_MEMO_LENGTH = 200

# 1=월 … 7=일. 레포가 이미 쓰는 말이다(`isoweekday`). Postgres 의 `dow` 는 0=일이라 한 칸
# 밀리는데, 두 규약이 한 코드베이스에 섞이면 요일이 하루씩 어긋난 채 조용히 돈다.
MIN_ISO_WEEKDAY = 1
MAX_ISO_WEEKDAY = 7

# 요일이 바뀌는 자리. **존마다 이레의 이 좌표에 전환점이 하나씩 반드시 있다**(모듈
# docstring) — 존을 여는 창구가 세우고, 지우는 편집을 저장 창구가 거절하고, 옛 존은
# `20260916_0001` 이 채웠다. 리터럴 `time(0, 0)` 을 판정 옆에 두면 그것이 요일 경계인지
# 그냥 이른 시각인지 읽는 사람이 다시 세야 한다.
DAY_START = time(0, 0)


class ZoneSchedule(BaseModel):
    """존 시간표의 전환점 하나 — `(zone_id, iso_weekday, at)` 로 식별된다.

    같은 존 같은 요일 같은 시각에 두 값이 못 생기는 것은 이 타입이 아니라 PK 가 진다
    (`pk_zone_schedules`). 한 인스턴스는 형제를 못 보므로 목록 안 충돌 판정은 도메인
    서비스가 아니라 저장소가 존 락 안에서 진다(`ZoneScheduleRepository` 모듈 docstring).
    """

    # `frozen=True` — 모듈 docstring의 "kind — 계산 속성에서 독립 필드로" 절이 근거다.
    # 대입 통로를 아예 없애 "검증을 마친 새 인스턴스로 갈아 끼우는" 방식을 강제한다.
    model_config = ConfigDict(validate_default=True, frozen=True)

    zone_id: UUID
    iso_weekday: int = Field(ge=MIN_ISO_WEEKDAY, le=MAX_ISO_WEEKDAY)  # 1=월 … 7=일
    at: time  # 전환 시각. `06:50` 도 `07:09` 도 그대로 들어간다

    # 전환점 종류 — `SETPOINT`·`OFF`·`RULE`. 기본값 `OFF` 는 `setpoint_c`·`rule` 의 기본값
    # (둘 다 `None`)과 함께 아무것도 안 넘겨도 일관된 "끄기" 전환점이 서게 한다.
    kind: ScheduleKind = ScheduleKind.OFF

    # None 은 끄기라 범위를 재지 않는다 — 재면 "끄기" 를 표현할 값이 사라진다.
    # `kind=SETPOINT` 일 때만 값이 있다 — 관계는 `validate_kind_shape` 가 잰다.
    setpoint_c: int | None = Field(default=None, ge=MIN_SETPOINT_C, le=MAX_SETPOINT_C)

    # `kind=RULE` 일 때만 값이 있다 — `setpoint_c` 와 완전 배타적이다(모듈 docstring).
    rule: ZoneScheduleRule | None = Field(default=None)

    # **메모가 좌표에 붙는다** — 사장님이 온도 바꾸기 시트에서 *"왜 이 온도인가"* 를 적는
    # 칸이고, 저장 단위가 전환점이라 붙을 자리가 여기밖에 없다. 존에 붙이면 *"이 시각에는
    # 왜"* 를 못 적고, 요일에 붙이면 같은 요일의 전환점 둘이 한 문장을 나눠 갖는다.
    #
    # `None` 은 **안 적었다**다 — 빈 문자열과 갈리지만 그 둘을 여기서 접지 않는다. 접으면
    # *"지웠다"* 를 표현할 값이 사라지고(메모를 지우는 편집이 `null` 을 보낸다), 채널이
    # 보낸 것을 저장이 말없이 고치는 자리가 생긴다.
    memo: str | None = Field(default=None, max_length=MAX_MEMO_LENGTH)

    @model_validator(mode="after")
    def validate_kind_shape(self) -> "ZoneSchedule":
        """`kind`·`setpoint_c`·`rule` 이 짝이 맞는지 — 셋의 **관계**를 재는 마지막 방어선.

        `frozen=True` 라 구성 시점 한 번만 돈다(대입 재검증이 없다) — 모듈 docstring의
        전환 배경 그대로다. 저장 CHECK(`ck_zone_schedules_kind_value`)가 DB 쪽 같은
        자리를 지키므로, 이 검증자를 지나도 CHECK 가 어긋난 값을 막는 이중 방어가 있다.
        """
        if self.kind is ScheduleKind.SETPOINT:
            if self.setpoint_c is None or self.rule is not None:
                raise ValueError("kind=SETPOINT 이면 setpoint_c 가 있고 rule 은 없어야 합니다")
        elif self.kind is ScheduleKind.OFF:
            if self.setpoint_c is not None or self.rule is not None:
                raise ValueError("kind=OFF 면 setpoint_c 와 rule 이 모두 없어야 합니다")
        elif self.kind is ScheduleKind.RULE:
            if self.setpoint_c is not None or self.rule is None:
                raise ValueError("kind=RULE 이면 setpoint_c 는 없고 rule 은 있어야 합니다")
        return self

    @classmethod
    def of_value(
        cls,
        *,
        zone_id: UUID,
        iso_weekday: int,
        at: time,
        setpoint_c: int | None = None,
        rule: ZoneScheduleRule | dict | None = None,
        memo: str | None = None,
    ) -> "ZoneSchedule":
        """`setpoint_c`·`rule` 의 모양에서 `kind` 를 스스로 정해 세운다.

        편집 창구(`SaveZoneScheduleUsecase._to_schedule`)는 값을 그대로 건넨다 — 종류를
        고르는 판정을 채널마다 다시 하면 규칙이 두 벌이 된다(R10). `kind` 를 직접 골라야
        하는 자리(저장소 행 복원 등, 이미 정본 `kind` 를 쥐고 있는 자리)는 일반 생성자를
        쓴다.
        """
        if rule is not None:
            kind = ScheduleKind.RULE
        elif setpoint_c is not None:
            kind = ScheduleKind.SETPOINT
        else:
            kind = ScheduleKind.OFF
        return cls(
            zone_id=zone_id,
            iso_weekday=iso_weekday,
            at=at,
            kind=kind,
            setpoint_c=setpoint_c,
            rule=rule,
            memo=memo,
        )
