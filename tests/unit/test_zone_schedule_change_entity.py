"""이력 한 줄의 불변식과 어휘 짝 테스트.

행 **하나만으로 답하는 것**을 재는 자리다. *"이 묶음이 이미 물렸나"* 는 형제 행을 봐야
정해지므로 되돌리기 창구가 진다. 여기서 못박는 것은 여섯이다.

1. **좌표가 전·후 두 벌인가** — 전환점을 다른 시각으로 옮기는 편집이 한 행으로 오므로 한
   벌로는 *"어디서 어디로"* 를 못 적는다. 한쪽이 통째로 빈 것이 생성·삭제다.
2. **한 벌이 반쪽만 들면 거절하는가** — 요일만 있고 시각이 없는 값은 좌표가 아니라
   파편이라 되돌리기가 무엇을 되세울지 못 정한다. 저장 CHECK
   (`ck_zone_schedule_changes_coordinate_pair`)와 같은 규칙이다.
3. **`kind` 가 좌표에서 유도되고, 어긋나면 거절하는가** — 그 칸은 좌표 넷이 정하는
   이름이다(`kind_of`). 둘이 갈리면 추적 목록이 거짓을 말하고 되돌리기가 엉뚱한 동작을
   고른다. 저장 CHECK 로는 못 막는 짝이라 엔티티가 진다.
4. **`kind` 가 `after_c IS NULL` 의 모호함을 실제로 가르는가** — 끄기로 바꾼 행과 지운
   행이 값 칸만 보면 똑같이 생겼다. 둘을 못 가르면 되돌리기가 무엇을 해야 하는지도 안
   정해진다.
5. **`group_id` 를 단건도 드는가** — 안 들면 되돌리기가 "묶음이면 이렇게, 단건이면
   저렇게" 로 갈리고, 그중 덜 밟히는 쪽이 조용히 썩는다.
6. **존이 없어도 매장 귀속이 남는가**, **`before_c`/`after_c` 에 범위를 안 걸었는가** —
   앞엣것은 존이 지워진 행이 추적 목록에서 통째로 사라지는 것을 막고, 뒤엣것은 안전
   범위가 좁아지는 날 범위 밖 옛 값을 든 행이 복원에서 터지는 것을 막는다.

어휘 둘(`ScheduleChangeKind`·`ScheduleChangeCause`)의 값 집합도 여기서 지킨다 — 저장 CHECK 가
그 목록에서 조립되므로(`_sql_values`), 값이 늘어난 것을 여기서 먼저 본다.
"""

from datetime import datetime, time, timezone
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.core.domain.models.zone.enums.schedule_change_cause import ScheduleChangeCause
from app.core.domain.models.zone.enums.schedule_change_kind import ScheduleChangeKind
from app.core.domain.models.zone.schedule_change import (
    Coordinate,
    ZoneScheduleChange,
    kind_of,
)


NOW = datetime(2026, 8, 21, 12, 0, tzinfo=timezone.utc)
GROUP_ID = uuid4()
STORE_ID = uuid4()
ZONE_ID = uuid4()
MEMBER_ID = uuid4()

# 기본 좌표 — 값만 바뀐 행이라 전·후가 같다(`UPDATED`).
HERE: Coordinate = (1, time(7, 0))

# NOTE `kind` 를 안 넘기면 좌표에서 유도한다는 뜻의 자리표. `None` 을 쓰면 "빈 kind" 와
# 안 갈려서 못 쓴다 — 그 칸은 nullable 이 아니다.
DERIVE = object()


def _change(
    *,
    group_id=GROUP_ID,
    zone_id=ZONE_ID,
    before: Coordinate | None = HERE,
    after: Coordinate | None = HERE,
    kind=DERIVE,
    before_c: int | None = 23,
    after_c: int | None = 22,
    cause: ScheduleChangeCause = ScheduleChangeCause.FEEDBACK,
    actor_member_id=MEMBER_ID,
    created_at: datetime = NOW,
    **overrides,
) -> ZoneScheduleChange:
    """좌표를 두 벌로 받아 이력 한 줄을 세운다.

    `kind` 를 안 주면 좌표가 정한다 — 대부분의 테스트가 어휘를 손으로 안 적게 하려는
    것이고, 어긋난 `kind` 를 재는 테스트만 그 값을 명시한다. `overrides` 는 좌표 반쪽만
    든 행처럼 `(요일, 시각)` 짝으로는 못 만드는 모양을 세우는 자리다.
    """
    fields = {
        "before_iso_weekday": before[0] if before else None,
        "before_at": before[1] if before else None,
        "after_iso_weekday": after[0] if after else None,
        "after_at": after[1] if after else None,
    }
    fields.update(overrides)
    return ZoneScheduleChange(
        id=uuid4(),
        group_id=group_id,
        store_id=STORE_ID,
        zone_id=zone_id,
        kind=kind_of(before, after) if kind is DERIVE else kind,
        before_c=before_c,
        after_c=after_c,
        cause=cause,
        actor_member_id=actor_member_id,
        created_at=created_at,
        **fields,
    )


class TestKindOf:
    """좌표 두 벌이 어떤 어휘를 말하는가 — 검증기와 되돌리기가 같이 쓰는 잣대다."""

    def test_전_좌표가_없으면_생성이다(self):
        assert kind_of(None, HERE) is ScheduleChangeKind.CREATED

    def test_후_좌표가_없으면_삭제다(self):
        assert kind_of(HERE, None) is ScheduleChangeKind.DELETED

    def test_좌표가_같으면_값변경이다(self):
        assert kind_of(HERE, (1, time(7, 0))) is ScheduleChangeKind.UPDATED

    def test_좌표가_다르면_이동이다(self):
        assert kind_of(HERE, (1, time(6, 50))) is ScheduleChangeKind.MOVED

    def test_요일만_달라도_이동이다(self):
        assert kind_of((1, time(7, 0)), (2, time(7, 0))) is ScheduleChangeKind.MOVED

    def test_양쪽이_다_비면_거절한다(self):
        # 아무 일도 안 일어난 이력이라 부를 이름이 없다.
        with pytest.raises(ValueError):
            kind_of(None, None)

    def test_맞바꿈이_역연산이다(self):
        """되돌리기는 좌표를 맞바꾼 뒤 이 함수로 새 행의 `kind` 를 정한다.

        생성을 맞바꾸면 삭제가, 이동을 맞바꾸면 반대 방향 이동이 그대로 나와야 한다 —
        안 그러면 되돌리기가 어휘를 따로 지어내고 그 자리가 여기와 갈린다.
        """
        moved_to = (1, time(6, 50))
        assert kind_of(HERE, None) is ScheduleChangeKind.DELETED
        assert kind_of(None, HERE) is ScheduleChangeKind.CREATED
        assert kind_of(moved_to, HERE) is ScheduleChangeKind.MOVED


class TestKind:
    def test_끄기로_바꾼_것과_지운_것이_갈린다(self):
        # 둘 다 after_c 가 비어 있다 — `kind` 가 없으면 값 칸만으로는 같은 행이다.
        # 갈리는 것은 좌표다: 끄기는 후 좌표가 남고, 삭제는 그것까지 빈다.
        turned_off = _change(after_c=None)
        deleted = _change(after=None, after_c=None)
        assert turned_off.after_c == deleted.after_c
        assert (turned_off.kind, deleted.kind) == (
            ScheduleChangeKind.UPDATED,
            ScheduleChangeKind.DELETED,
        )

    def test_새로_선_전환점은_이전_값이_없다(self):
        created = _change(before=None, before_c=None, after_c=23)
        assert created.kind is ScheduleChangeKind.CREATED
        assert created.before_c is None

    def test_어휘는_네_값이다(self):
        # 저장 CHECK 가 이 목록에서 조립된다 — 값이 늘면 마이그레이션도 함께 움직여야 한다.
        assert {kind.value for kind in ScheduleChangeKind} == {
            "CREATED",
            "UPDATED",
            "MOVED",
            "DELETED",
        }

    def test_모르는_값은_안_들어온다(self):
        with pytest.raises(ValidationError):
            _change(kind="REMOVED")


class TestKindMatchesCoordinates:
    """`kind` 는 좌표에서 유도된다 — 손으로 적은 값이 어긋나면 생성자가 거절한다."""

    def test_생성인데_값변경이라_적으면_거절한다(self):
        with pytest.raises(ValidationError):
            _change(before=None, kind=ScheduleChangeKind.UPDATED)

    def test_삭제인데_값변경이라_적으면_거절한다(self):
        with pytest.raises(ValidationError):
            _change(after=None, kind=ScheduleChangeKind.UPDATED)

    def test_이동인데_값변경이라_적으면_거절한다(self):
        with pytest.raises(ValidationError):
            _change(after=(1, time(6, 50)), kind=ScheduleChangeKind.UPDATED)

    def test_값변경인데_이동이라_적으면_거절한다(self):
        with pytest.raises(ValidationError):
            _change(kind=ScheduleChangeKind.MOVED)

    def test_좌표와_맞는_어휘는_통과한다(self):
        assert _change(kind=ScheduleChangeKind.UPDATED).kind is ScheduleChangeKind.UPDATED


class TestMoved:
    """전환점이 옮겨진 행 — 좌표 한 벌이던 시절에는 적을 수 없던 사건이다."""

    def test_시각을_옮긴_행은_이동이다(self):
        moved = _change(after=(1, time(6, 50)))
        assert moved.kind is ScheduleChangeKind.MOVED
        assert (moved.before_coordinate, moved.after_coordinate) == (
            (1, time(7, 0)),
            (1, time(6, 50)),
        )

    def test_요일을_옮긴_행도_이동이다(self):
        assert _change(after=(3, time(7, 0))).kind is ScheduleChangeKind.MOVED

    def test_값이_함께_바뀐_이동도_이동이다(self):
        """어휘를 더 쪼개지 않는다 — 되돌리기가 좌표와 값을 **함께** 되돌린다."""
        moved = _change(after=(1, time(6, 50)), before_c=23, after_c=25)
        assert moved.kind is ScheduleChangeKind.MOVED
        assert (moved.before_c, moved.after_c) == (23, 25)


class TestCause:
    def test_어휘는_다섯_값이다(self):
        assert {cause.value for cause in ScheduleChangeCause} == {
            "FEEDBACK",
            "FEEDBACK_EXPAND",
            "OPERATOR",
            "REVERT",
            "MIGRATION",
        }

    def test_운영자가_고친_것도_같은_표에_남는다(self):
        # 사장님 눈에는 우리가 고친 것과 자기가 누른 것이 구분되지 않는다 — 한 목록에 떠야 갈린다.
        operator = _change(cause=ScheduleChangeCause.OPERATOR)
        assert operator.cause is ScheduleChangeCause.OPERATOR

    def test_이관이_만든_행은_누른_사람이_없다(self):
        migrated = _change(cause=ScheduleChangeCause.MIGRATION, actor_member_id=None)
        assert migrated.actor_member_id is None

    def test_모르는_값은_안_들어온다(self):
        with pytest.raises(ValidationError):
            _change(cause="AUTO_TUNE")


class TestGrouping:
    def test_단건도_자기_그룹을_가진다(self):
        # 되돌리기가 group_id 로 긁는 한 갈래로 끝나려면 단건에도 묶음이 있어야 한다.
        assert _change().group_id is not None

    def test_확장은_같은_묶음을_공유한다(self):
        shared = uuid4()
        pressed = _change(group_id=shared, cause=ScheduleChangeCause.FEEDBACK)
        spread = _change(
            group_id=shared,
            before=(1, time(16, 0)),
            after=(1, time(16, 0)),
            cause=ScheduleChangeCause.FEEDBACK_EXPAND,
        )
        assert pressed.group_id == spread.group_id
        assert pressed.cause is not spread.cause


class TestCoordinate:
    def test_요일_범위_밖은_거절한다(self):
        # 저장 CHECK(`ck_zone_schedule_changes_weekday`)와 같은 범위다. 두 벌 다 걸린다.
        with pytest.raises(ValidationError):
            _change(before=(0, time(7, 0)))
        with pytest.raises(ValidationError):
            _change(after=(8, time(7, 0)))

    def test_격자에_없는_시각도_그대로_남는다(self):
        assert _change(after=(1, time(6, 50))).after_at == time(6, 50)

    def test_좌표_프로퍼티가_요일과_시각을_한_짝으로_낸다(self):
        change = _change(before=(2, time(7, 0)), after=(2, time(8, 30)))
        assert change.before_coordinate == (2, time(7, 0))
        assert change.after_coordinate == (2, time(8, 30))

    def test_없는_쪽_좌표_프로퍼티는_None_이다(self):
        assert _change(before=None).before_coordinate is None
        assert _change(after=None).after_coordinate is None

    def test_전_좌표를_반쪽만_들면_거절한다(self):
        # 요일만·시각만 든 값은 좌표가 아니라 파편이다.
        with pytest.raises(ValidationError):
            _change(before_at=None)
        with pytest.raises(ValidationError):
            _change(before_iso_weekday=None)

    def test_후_좌표를_반쪽만_들면_거절한다(self):
        with pytest.raises(ValidationError):
            _change(after_at=None)
        with pytest.raises(ValidationError):
            _change(after_iso_weekday=None)

    def test_양쪽_좌표가_다_비면_거절한다(self):
        # 아무 일도 안 일어난 이력이다. 저장 CHECK 도 같은 규칙을 든다.
        with pytest.raises(ValidationError):
            _change(before=None, after=None, kind=ScheduleChangeKind.DELETED)


class TestOwnership:
    def test_존이_없어도_매장_귀속이_남는다(self):
        # 존 삭제 슬롯이 이 참조를 풀고 나면 zone_id 가 빈다 — 그래도 추적 목록에 뜬다.
        orphaned = _change(zone_id=None)
        assert orphaned.zone_id is None
        assert orphaned.store_id == STORE_ID


class TestValueRange:
    def test_안전_범위_밖_옛_값도_실어_나른다(self):
        # 이력 표에는 18~30 CHECK 가 없다. 여기서 막으면 범위가 좁아지는 날 복원이 통째로 터진다.
        assert _change(before_c=16, after_c=17).before_c == 16

    def test_두_값_모두_비어_있을_수_있다(self):
        # 끄기 구간을 지운 행이다 — 값 칸만으로는 아무 말도 못 하고 좌표가 답한다.
        blank = _change(after=None, before_c=None, after_c=None)
        assert (blank.before_c, blank.after_c) == (None, None)
        assert blank.kind is ScheduleChangeKind.DELETED


class TestTimezone:
    def test_naive_created_at_은_안_들인다(self):
        # timestamptz 컬럼이 이 규칙을 안 막는다 — 목록 정렬 축이라 한 벌만 어긋나도 순서가 뒤집힌다.
        with pytest.raises(ValidationError):
            _change(created_at=datetime(2026, 8, 21, 12, 0))
