"""이력 한 줄의 불변식과 어휘 짝 테스트.

행 **하나만으로 답하는 것**을 재는 자리다. *"이 묶음이 이미 물렸나"* 는 형제 행을 봐야
정해지므로 되돌리기 창구가 진다. 여기서 못박는 것은 넷이다.

1. **`kind` 가 `after_c IS NULL` 의 모호함을 실제로 가르는가** — 끄기로 바꾼 행과 지운 행이
   값 칸만 보면 똑같이 생겼다. 둘을 못 가르면 되돌리기가 무엇을 해야 하는지도 안 정해진다.
2. **`group_id` 를 단건도 드는가** — 안 들면 되돌리기가 "묶음이면 이렇게, 단건이면 저렇게"
   로 갈리고, 그중 덜 밟히는 쪽이 조용히 썩는다.
3. **존이 없어도 매장 귀속이 남는가** — 존이 지워졌을 때 행이 미아가 되면 추적 목록에서
   통째로 사라진다.
4. **`before_c`/`after_c` 에 범위를 안 걸었는가** — 이력 표에는 그 CHECK 가 없다. 걸어 두면
   안전 범위가 좁아지는 날 범위 밖 옛 값을 든 행이 복원에서 터져 목록이 통으로 죽는다.

어휘 둘(`ScheduleChangeKind`·`ScheduleChangeCause`)의 값 집합도 여기서 지킨다 — 저장 CHECK 가
그 목록에서 조립되므로(`_sql_values`), 값이 늘어난 것을 여기서 먼저 본다.
"""

from datetime import datetime, time, timezone
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.core.domain.models.zone.enums.schedule_change_cause import ScheduleChangeCause
from app.core.domain.models.zone.enums.schedule_change_kind import ScheduleChangeKind
from app.core.domain.models.zone.schedule_change import ZoneScheduleChange


NOW = datetime(2026, 8, 21, 12, 0, tzinfo=timezone.utc)
GROUP_ID = uuid4()
STORE_ID = uuid4()
ZONE_ID = uuid4()
MEMBER_ID = uuid4()


def _change(
    *,
    group_id=GROUP_ID,
    zone_id=ZONE_ID,
    iso_weekday: int = 1,
    at: time = time(7, 0),
    kind: ScheduleChangeKind = ScheduleChangeKind.UPDATED,
    before_c: int | None = 23,
    after_c: int | None = 22,
    cause: ScheduleChangeCause = ScheduleChangeCause.FEEDBACK,
    actor_member_id=MEMBER_ID,
    created_at: datetime = NOW,
) -> ZoneScheduleChange:
    return ZoneScheduleChange(
        id=uuid4(),
        group_id=group_id,
        store_id=STORE_ID,
        zone_id=zone_id,
        iso_weekday=iso_weekday,
        at=at,
        kind=kind,
        before_c=before_c,
        after_c=after_c,
        cause=cause,
        actor_member_id=actor_member_id,
        created_at=created_at,
    )


class TestKind:
    def test_끄기로_바꾼_것과_지운_것이_갈린다(self):
        # 둘 다 after_c 가 비어 있다 — `kind` 가 없으면 이력만 보고는 같은 행이다.
        turned_off = _change(kind=ScheduleChangeKind.UPDATED, after_c=None)
        deleted = _change(kind=ScheduleChangeKind.DELETED, after_c=None)
        assert turned_off.after_c == deleted.after_c
        assert turned_off.kind != deleted.kind

    def test_새로_선_전환점은_이전_값이_없다(self):
        created = _change(kind=ScheduleChangeKind.CREATED, before_c=None, after_c=23)
        assert created.before_c is None

    def test_어휘는_세_값뿐이다(self):
        # 저장 CHECK 가 이 목록에서 조립된다 — 값이 늘면 마이그레이션도 함께 움직여야 한다.
        assert {kind.value for kind in ScheduleChangeKind} == {"CREATED", "UPDATED", "DELETED"}

    def test_모르는_값은_안_들어온다(self):
        with pytest.raises(ValidationError):
            _change(kind="REMOVED")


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
        spread = _change(group_id=shared, cause=ScheduleChangeCause.FEEDBACK_EXPAND, at=time(16, 0))
        assert pressed.group_id == spread.group_id
        assert pressed.cause is not spread.cause


class TestCoordinate:
    def test_요일_범위_밖은_거절한다(self):
        # 저장 CHECK(`ck_zone_schedule_changes_weekday`)와 같은 범위다.
        with pytest.raises(ValidationError):
            _change(iso_weekday=0)
        with pytest.raises(ValidationError):
            _change(iso_weekday=8)

    def test_격자에_없는_시각도_그대로_남는다(self):
        assert _change(at=time(6, 50)).at == time(6, 50)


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
        # 끄기 구간을 지운 행이다 — 값 칸만으로는 아무 말도 못 하고 `kind` 가 답한다.
        blank = _change(kind=ScheduleChangeKind.DELETED, before_c=None, after_c=None)
        assert (blank.before_c, blank.after_c) == (None, None)


class TestTimezone:
    def test_naive_created_at_은_안_들인다(self):
        # timestamptz 컬럼이 이 규칙을 안 막는다 — 목록 정렬 축이라 한 벌만 어긋나도 순서가 뒤집힌다.
        with pytest.raises(ValidationError):
            _change(created_at=datetime(2026, 8, 21, 12, 0))
