"""domain/models/zone — ZoneSchedule 전환점 하나의 불변식 테스트.

전환점 **한 인스턴스만으로 답하는 것**을 재는 자리다. 목록 전체를 봐야 나오는 판정(앞선
마지막 전환점 · 다음 전환점 · 좌표 겹침)은 `tests/unit/test_zone_schedule_service.py` 가 진다.
여기서 못박는 것은 셋이다.

1. **값 상수의 정본이 이 파일인가**(범위 둘과 메모 길이) — 18~30 을 채널 DTO 나 유즈케이스가 따로 적으면 값을
   넣는 경로가 넷이라(운영자 창구 · 점주 창구 · 이관 · 피드백) 규칙이 경로마다 갈린다.
2. **`setpoint_c is None` 이 끄기로 살아 있는가** — 범위 검사가 None 까지 재면 "끄기" 를
   표현할 값이 사라진다. 저장 CHECK(`ck_zone_schedules_temp`)가 같은 예외를 들고 있다.
3. **자연키가 식별자인가** — 채번 `id` 도 그것을 만드는 팩토리도 없다(`Device` 와 같은 모양).
   여기에 `id` 가 생기는 순간 좌표 유일성을 UNIQUE 로 한 벌 더 걸어야 한다.

S3 — `kind` 가 계산 속성에서 독립 필드로 승격했고 모델이 `frozen=True` 다(`TestFrozen`).
`kind`·`setpoint_c`·`rule` 세 칸의 짝은 `TestKindShape` 가, 그 짝을 스스로 고르는 팩토리
`of_value` 는 `TestOfValue` 가 잰다. `ZoneScheduleRule` 자체의 값 규칙(조건 개수·비교·
`threshold_c`)은 `tests/unit/test_zone_schedule_rule_value.py` 가 잰다.
"""

from datetime import time
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.core.domain.models.zone.enums.schedule_kind import ScheduleKind
from app.core.domain.models.zone.schedule import (
    MAX_ISO_WEEKDAY,
    MAX_MEMO_LENGTH,
    MAX_SETPOINT_C,
    MIN_ISO_WEEKDAY,
    MIN_SETPOINT_C,
    ZoneSchedule,
)
from app.core.domain.models.zone.values.rule import ZoneScheduleRule


ZONE_ID = uuid4()

_RULE = ZoneScheduleRule.model_validate(
    {
        "rules": [
            {
                "id": "high-temp",
                "comparison": "AT_LEAST",
                "threshold_c": 25,
                "action": "SETPOINT",
                "setpoint_c": 23,
            }
        ]
    }
)


def _schedule(
    *,
    iso_weekday: int = 1,
    at: time = time(7, 0),
    setpoint_c: int | None = 23,
    memo: str | None = None,
) -> ZoneSchedule:
    # `of_value` 로 만든다 — `kind` 를 `setpoint_c`/`rule` 모양에서 스스로 고른다. 어긋난
    # `kind` 를 직접 조립하는 테스트는 일반 생성자를 쓴다(`TestKindShape`).
    return ZoneSchedule.of_value(
        zone_id=ZONE_ID, iso_weekday=iso_weekday, at=at, setpoint_c=setpoint_c, memo=memo
    )


class TestCoordinate:
    def test_존과_좌표와_값을_그대로_받는다(self):
        schedule = _schedule(iso_weekday=3, at=time(14, 30), setpoint_c=23)
        assert schedule.zone_id == ZONE_ID
        assert schedule.iso_weekday == 3
        assert schedule.at == time(14, 30)
        assert schedule.setpoint_c == 23

    def test_격자에_없는_시각도_그대로_들어간다(self):
        # 이 모델을 고른 이유 자체다 — 30분 격자였으면 06:50 이 07:00 으로 올라갔다.
        assert _schedule(at=time(6, 50)).at == time(6, 50)

    def test_시각_문자열은_time_으로_읽힌다(self):
        # 저장·전송이 "HH:MM" 을 나르는 자리가 있어도 필드 타입이 time 으로 접는다.
        assert _schedule(at="07:09").at == time(7, 9)

    def test_채번_식별자가_없다(self):
        # 자연키가 식별자다 — `id` 필드도, 그것을 만드는 팩토리도 두지 않는다.
        assert "id" not in ZoneSchedule.model_fields
        assert not hasattr(ZoneSchedule, "provision")


class TestIsoWeekday:
    def test_월요일과_일요일이_경계다(self):
        assert _schedule(iso_weekday=MIN_ISO_WEEKDAY).iso_weekday == 1
        assert _schedule(iso_weekday=MAX_ISO_WEEKDAY).iso_weekday == 7

    def test_영은_거절한다(self):
        # Postgres 의 `dow` 는 0=일이다. 그 규약이 섞여 들어오면 요일이 하루씩 밀린다.
        with pytest.raises(ValueError):
            _schedule(iso_weekday=0)

    def test_여덟은_거절한다(self):
        with pytest.raises(ValueError):
            _schedule(iso_weekday=8)


class TestSetpointRange:
    def test_아래_경계는_들어간다(self):
        assert _schedule(setpoint_c=MIN_SETPOINT_C).setpoint_c == 18

    def test_위_경계는_들어간다(self):
        assert _schedule(setpoint_c=MAX_SETPOINT_C).setpoint_c == 30

    def test_아래_경계_밖은_거절한다(self):
        with pytest.raises(ValueError):
            _schedule(setpoint_c=MIN_SETPOINT_C - 1)

    def test_위_경계_밖은_거절한다(self):
        with pytest.raises(ValueError):
            _schedule(setpoint_c=MAX_SETPOINT_C + 1)

    def test_범위_밖_대입은_새_인스턴스_구성에서도_거절한다(self):
        # `frozen=True` 라 대입 자체가 없다(`TestFrozen`) — 피드백이 이 값을 ±1℃ 씩 미는
        # 자리는 새 인스턴스를 구성하는 방식으로 바뀌었고, 그 구성이 범위를 재는 유일한
        # 관문이다.
        with pytest.raises(ValueError):
            _schedule(setpoint_c=MAX_SETPOINT_C + 1)


class TestOff:
    def test_None_이_끄기다(self):
        # 별도 플래그가 없다 — 저장도 `setpoint_c NULL` 하나로 같은 뜻을 담는다.
        assert _schedule(setpoint_c=None).setpoint_c is None

    def test_기본값도_끄기다(self):
        assert ZoneSchedule(zone_id=ZONE_ID, iso_weekday=1, at=time(20, 0)).setpoint_c is None


class TestFrozen:
    """S3 — `kind` 가 계산 속성에서 독립 필드로 승격하며 모델 전체가 `frozen=True` 로 바뀌었다.

    `validate_assignment` 아래에서 교차 검증자(`validate_kind_shape`)는 대입을 먼저
    저장하고 나서 거절해, 거절 뒤에도 인스턴스가 깨진 채 남을 수 있었다(`schedule.py`
    모듈 docstring). `frozen=True` 는 대입 통로 자체를 없애 그 위험을 구조적으로
    제거한다 — 바뀐 값은 늘 새 인스턴스로 갈아 끼운다.
    """

    def test_필드_대입이_전부_막힌다(self):
        schedule = _schedule(setpoint_c=23)
        with pytest.raises(ValidationError):
            schedule.setpoint_c = 24
        with pytest.raises(ValidationError):
            schedule.memo = "고친 메모"
        with pytest.raises(ValidationError):
            schedule.at = time(8, 0)

    def test_kind_대입도_막힌다(self):
        schedule = _schedule()
        with pytest.raises(ValidationError):
            schedule.kind = ScheduleKind.OFF


class TestKindShape:
    """`kind`·`setpoint_c`·`rule` 세 칸의 짝을 `validate_kind_shape` 가 잰다(S3).

    `kind` 가 독립 필드가 되며 "어긋난 조합" 을 만들 통로가 생겼다 — 이 클래스가 그 통로를
    직접 두드려 막혔는지를 잰다. 정상 조합은 `TestOfValue` 가 잰다.
    """

    def test_SETPOINT_인데_설정_온도가_없으면_거절한다(self):
        with pytest.raises(ValidationError):
            ZoneSchedule(zone_id=ZONE_ID, iso_weekday=1, at=time(7, 0), kind=ScheduleKind.SETPOINT)

    def test_SETPOINT_인데_규칙도_실리면_거절한다(self):
        with pytest.raises(ValidationError):
            ZoneSchedule(
                zone_id=ZONE_ID,
                iso_weekday=1,
                at=time(7, 0),
                kind=ScheduleKind.SETPOINT,
                setpoint_c=23,
                rule=_RULE,
            )

    def test_OFF_인데_설정_온도가_있으면_거절한다(self):
        with pytest.raises(ValidationError):
            ZoneSchedule(zone_id=ZONE_ID, iso_weekday=1, at=time(7, 0), kind=ScheduleKind.OFF, setpoint_c=23)

    def test_OFF_인데_규칙이_있으면_거절한다(self):
        with pytest.raises(ValidationError):
            ZoneSchedule(zone_id=ZONE_ID, iso_weekday=1, at=time(7, 0), kind=ScheduleKind.OFF, rule=_RULE)

    def test_RULE_인데_규칙이_없으면_거절한다(self):
        with pytest.raises(ValidationError):
            ZoneSchedule(zone_id=ZONE_ID, iso_weekday=1, at=time(23, 0), kind=ScheduleKind.RULE)

    def test_RULE_인데_설정_온도도_있으면_거절한다(self):
        with pytest.raises(ValidationError):
            ZoneSchedule(
                zone_id=ZONE_ID,
                iso_weekday=1,
                at=time(23, 0),
                kind=ScheduleKind.RULE,
                setpoint_c=23,
                rule=_RULE,
            )

    def test_짝이_맞는_셋은_통과한다(self):
        ZoneSchedule(zone_id=ZONE_ID, iso_weekday=1, at=time(7, 0), kind=ScheduleKind.SETPOINT, setpoint_c=23)
        ZoneSchedule(zone_id=ZONE_ID, iso_weekday=1, at=time(20, 0), kind=ScheduleKind.OFF)
        ZoneSchedule(zone_id=ZONE_ID, iso_weekday=1, at=time(23, 0), kind=ScheduleKind.RULE, rule=_RULE)


class TestOfValue:
    """`ZoneSchedule.of_value` — `setpoint_c`·`rule` 의 모양에서 `kind` 를 스스로 고른다."""

    def test_설정_온도만_있으면_SETPOINT(self):
        schedule = ZoneSchedule.of_value(zone_id=ZONE_ID, iso_weekday=1, at=time(7, 0), setpoint_c=23)
        assert schedule.kind is ScheduleKind.SETPOINT
        assert schedule.rule is None

    def test_둘_다_없으면_OFF(self):
        schedule = ZoneSchedule.of_value(zone_id=ZONE_ID, iso_weekday=1, at=time(20, 0))
        assert schedule.kind is ScheduleKind.OFF

    def test_규칙만_있으면_RULE(self):
        schedule = ZoneSchedule.of_value(zone_id=ZONE_ID, iso_weekday=1, at=time(23, 0), rule=_RULE)
        assert schedule.kind is ScheduleKind.RULE
        assert schedule.setpoint_c is None

    def test_규칙을_dict로_주면_ZoneScheduleRule로_코어싱된다(self):
        # 요청 DTO 를 거친 편집 창구가 넘기는 모양이다 — dict 그대로 온다.
        schedule = ZoneSchedule.of_value(
            zone_id=ZONE_ID,
            iso_weekday=1,
            at=time(23, 0),
            rule={
                "rules": [
                    {
                        "id": "high-temp",
                        "comparison": "AT_LEAST",
                        "threshold_c": 25,
                        "action": "SETPOINT",
                        "setpoint_c": 23,
                    }
                ]
            },
        )
        assert isinstance(schedule.rule, ZoneScheduleRule)
        assert schedule.rule.rules[0].id == "high-temp"

    def test_설정_온도와_규칙을_함께_주면_거절한다(self):
        # `of_value` 는 `rule` 이 있으면 종류를 RULE 로 고르지만, `setpoint_c` 도 함께 왔으면
        # `kind=RULE` 인데 `setpoint_c` 가 있는 조합이 되어 `validate_kind_shape` 가
        # 막는다 — 동시 존재를 먼저 걸러내는 것은 이 팩토리가 아니라 모양 검증
        # (`ZoneScheduleOp.validate_shape`, `ZONE_SCHEDULE_OP_SHAPE_INVALID`) 몫이다.
        with pytest.raises(ValidationError):
            ZoneSchedule.of_value(zone_id=ZONE_ID, iso_weekday=1, at=time(23, 0), setpoint_c=23, rule=_RULE)


class TestScheduleKindVocabulary:
    def test_어휘는_네_값이다(self):
        # `ck_zone_schedules_kind` 가 같은 목록을 든다 — 값을 더하면 저장 제약도 함께
        # 고친다(형제 어휘 `ZoneStatus.test_어휘는_두_값이다` 와 같은 관례).
        assert {k.value for k in ScheduleKind} == {"SETPOINT", "OFF", "RULE", "MANUAL"}

    def test_문자열로도_읽힌다(self):
        # StrEnum 이라 저장·응답에서 원시 문자열과 그대로 견준다.
        assert ScheduleKind.SETPOINT == "SETPOINT"
        assert ScheduleKind.OFF == "OFF"
        assert ScheduleKind.RULE == "RULE"


class TestMemo:
    def test_적은_문장이_그대로_들어간다(self):
        assert _schedule(memo="점심 손님 몰릴 때라 1도 낮춤").memo == "점심 손님 몰릴 때라 1도 낮춤"

    def test_기본값은_안_적음이다(self):
        # `None` 이 *"안 적었다"* 다 — 빈 문자열과 갈리고, 저장도 NULL 하나로 같은 뜻을 담는다.
        assert _schedule().memo is None

    def test_빈_문자열을_None_으로_접지_않는다(self):
        # 접으면 채널이 보낸 것을 저장이 말없이 고치는 자리가 생긴다.
        assert _schedule(memo="").memo == ""

    def test_상한_길이는_들어간다(self):
        assert _schedule(memo="가" * MAX_MEMO_LENGTH).memo == "가" * MAX_MEMO_LENGTH

    def test_상한을_넘으면_거절한다(self):
        # 이 규칙의 주인이 여기 하나다 — 창구가 다시 재면 둘이 갈리는 날이 온다.
        with pytest.raises(ValueError):
            _schedule(memo="가" * (MAX_MEMO_LENGTH + 1))

    def test_상한을_넘으면_새_인스턴스_구성에서도_거절한다(self):
        # 편집이 메모를 고치는 자리(`SaveZoneScheduleUsecase.move_and_set`)는 이제 대입이
        # 아니라 새 인스턴스 구성이다(`TestFrozen`) — 그 구성이 범위를 재는 관문이다.
        with pytest.raises(ValueError):
            _schedule(memo="가" * (MAX_MEMO_LENGTH + 1))
