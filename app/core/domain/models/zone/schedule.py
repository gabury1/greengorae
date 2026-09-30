"""domain · Entity — 존 시간표의 전환점 하나."""

from __future__ import annotations

from datetime import time
from typing import ClassVar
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

    # 전환점 종류 — `SETPOINT`·`OFF`·`RULE`·`MANUAL`. 기본값 `OFF` 는 `setpoint_c`·`rule` 의
    # 기본값(둘 다 `None`)과 함께 아무것도 안 넘겨도 일관된 "끄기" 전환점이 서게 한다.
    kind: ScheduleKind = ScheduleKind.OFF

    # None 은 끄기라 범위를 재지 않는다 — 재면 "끄기" 를 표현할 값이 사라진다.
    # `kind=SETPOINT` 일 때만 값이 있다 — 관계는 `validate_kind_shape` 가 잰다.
    # NOTE `None` 만 보고 끄기라 읽으면 안 된다: `RULE`·`MANUAL` 도 이 칸이 비어 있다.
    # 끄기인지는 `kind` 가 말한다.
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
        elif self.kind is ScheduleKind.MANUAL:
            if self.setpoint_c is not None or self.rule is not None:
                raise ValueError("kind=MANUAL 이면 setpoint_c 와 rule 이 모두 없어야 합니다")
        return self

    # 값 모양에서 추론할 수 있는 종류 — 아래 `kind_of_value` 가 낼 수 있는 값 전부다.
    # 저장된 전환점의 종류가 이 밖이면 값만 봐서는 그 종류를 되짚을 수 없으므로, 그 전환점을
    # 고치는 편집은 종류를 실어야 한다(`SaveZoneScheduleUsecase`). `kind_of_value` 의 갈래를
    # 바꾸면 이 집합도 함께 바꾼다.
    INFERABLE_KINDS: ClassVar[frozenset[ScheduleKind]] = frozenset(
        {ScheduleKind.SETPOINT, ScheduleKind.OFF, ScheduleKind.RULE}
    )

    @staticmethod
    def kind_of_value(*, setpoint_c: int | None, rule: ZoneScheduleRule | dict | None) -> ScheduleKind:
        """`setpoint_c`·`rule` 의 모양이 가리키는 종류 — 규칙이 있으면 `RULE`, 온도가 있으면 `SETPOINT`, 둘 다 없으면 `OFF`.

        종류를 싣지 않은 편집이 어느 종류인지 정하는 자리이고, 종류를 실은 편집이 자기 값과
        어긋나는지 재는 자리(`ZoneScheduleOp.validate_shape`)도 같은 답을 쓴다 — 판정이 두
        벌이면 한쪽만 고친 날 *"여기선 되는데 저장이 거부"* 가 된다.

        낼 수 있는 종류는 `INFERABLE_KINDS` 가 전부다. 값 모양이 같은 종류가 둘이면 하나만
        추론되고, 다른 하나는 종류를 직접 말해야 세워진다.
        """
        if rule is not None:
            return ScheduleKind.RULE
        if setpoint_c is not None:
            return ScheduleKind.SETPOINT
        return ScheduleKind.OFF

    @classmethod
    def of_value(
        cls,
        *,
        zone_id: UUID,
        iso_weekday: int,
        at: time,
        kind: ScheduleKind | None = None,
        setpoint_c: int | None = None,
        rule: ZoneScheduleRule | dict | None = None,
        memo: str | None = None,
    ) -> "ZoneSchedule":
        """받은 `kind` 로 세우고, 안 받았으면 `setpoint_c`·`rule` 의 모양에서 스스로 정한다.

        편집 창구(`SaveZoneScheduleUsecase._to_schedule`)는 편집이 실은 종류와 값을 그대로
        건넨다 — 종류를 고르는 판정을 채널마다 다시 하면 규칙이 두 벌이 된다(R10). 받은
        종류가 값과 짝이 맞는지는 생성자가 잰다(`validate_kind_shape`). `kind` 를 늘 쥐고
        있는 자리(저장소 행 복원 등)는 일반 생성자를 쓴다.
        """
        return cls(
            zone_id=zone_id,
            iso_weekday=iso_weekday,
            at=at,
            kind=kind if kind is not None else cls.kind_of_value(setpoint_c=setpoint_c, rule=rule),
            setpoint_c=setpoint_c,
            rule=rule,
            memo=memo,
        )
