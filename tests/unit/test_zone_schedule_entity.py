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
"""

from datetime import time
from uuid import uuid4

import pytest

from app.core.domain.models.zone.enums.schedule_kind import ScheduleKind
from app.core.domain.models.zone.schedule import (
    MAX_ISO_WEEKDAY,
    MAX_MEMO_LENGTH,
    MAX_SETPOINT_C,
    MIN_ISO_WEEKDAY,
    MIN_SETPOINT_C,
    ZoneSchedule,
)


ZONE_ID = uuid4()


def _schedule(
    *,
    iso_weekday: int = 1,
    at: time = time(7, 0),
    setpoint_c: int | None = 23,
    memo: str | None = None,
) -> ZoneSchedule:
    return ZoneSchedule(zone_id=ZONE_ID, iso_weekday=iso_weekday, at=at, setpoint_c=setpoint_c, memo=memo)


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

    def test_범위_밖_대입도_거절한다(self):
        # `validate_assignment` 를 켠 이유 — 피드백이 이 값을 ±1℃ 씩 대입으로 민다.
        schedule = _schedule(setpoint_c=MAX_SETPOINT_C)
        with pytest.raises(ValueError):
            schedule.setpoint_c = MAX_SETPOINT_C + 1
        assert schedule.setpoint_c == MAX_SETPOINT_C


class TestOff:
    def test_None_이_끄기다(self):
        # 별도 플래그가 없다 — 저장도 `setpoint_c NULL` 하나로 같은 뜻을 담는다.
        assert _schedule(setpoint_c=None).setpoint_c is None

    def test_기본값도_끄기다(self):
        assert ZoneSchedule(zone_id=ZONE_ID, iso_weekday=1, at=time(20, 0)).setpoint_c is None


class TestKind:
    """`kind` 는 독립 필드가 아니라 `setpoint_c` 에서 계산된 값이다(판단 근거는
    `ZoneSchedule.kind` property docstring). 그래서 "어긋난 조합" 자체가 생성 통로가 없다."""

    def test_설정_온도가_있으면_SETPOINT(self):
        assert _schedule(setpoint_c=23).kind is ScheduleKind.SETPOINT

    def test_설정_온도가_없으면_OFF(self):
        assert _schedule(setpoint_c=None).kind is ScheduleKind.OFF

    def test_setpoint_c_대입에_따라_같이_바뀐다(self):
        # 계산값이라 대입 하나로 항상 옳은 답이 나온다 — 두 필드를 따로 맞출 필요가 없다.
        schedule = _schedule(setpoint_c=23)
        assert schedule.kind is ScheduleKind.SETPOINT

        schedule.setpoint_c = None
        assert schedule.kind is ScheduleKind.OFF

    def test_kind_에_직접_대입할_수_없다(self):
        # 세터가 없다 — 어긋난 kind 를 만들 통로 자체가 없다(C2).
        schedule = _schedule()
        with pytest.raises(AttributeError):
            schedule.kind = ScheduleKind.OFF

    def test_어휘는_두_값이다(self):
        # `ck_zone_schedules_kind` 가 같은 목록을 든다 — 값을 더하면 저장 제약도 함께
        # 고친다(형제 어휘 `ZoneStatus.test_어휘는_두_값이다` 와 같은 관례).
        assert {k.value for k in ScheduleKind} == {"SETPOINT", "OFF"}

    def test_문자열로도_읽힌다(self):
        # StrEnum 이라 저장·응답에서 원시 문자열과 그대로 견준다.
        assert ScheduleKind.SETPOINT == "SETPOINT"
        assert ScheduleKind.OFF == "OFF"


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

    def test_상한을_넘는_대입도_거절한다(self):
        # 편집이 메모를 대입으로 고치는 자리가 있다(`SaveZoneScheduleUsecase.move_and_set`).
        schedule = _schedule(memo="짧은 메모")
        with pytest.raises(ValueError):
            schedule.memo = "가" * (MAX_MEMO_LENGTH + 1)
        assert schedule.memo == "짧은 메모"
