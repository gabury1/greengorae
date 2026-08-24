"""운영자 추적 창구의 단위 테스트 — Fake 조회 포트로 돈다.

여기서 재는 것은 **유즈케이스가 소유한 것들**이다: 여분 한 건으로 다음 페이지를 판정하는가,
그 여분을 응답에서 잘라내는가, 커서가 왕복하는가, 손상된 커서를 어느 어휘로 접는가.

**여기서 안 재는 것**: 조인 방향·keyset SQL(`test_zone_schedule_change_queries_contract.py`),
응답 바이트(`tests/wire/`).
"""

from datetime import datetime, time, timedelta, timezone
from uuid import UUID, uuid4

import pytest

from app.common.error import AppException, ZoneErrorCode
from app.core.application.insights.list_zone_schedule_changes_usecase import (
    ZONE_SCHEDULE_CHANGES_CURSOR,
    ListZoneScheduleChangesUsecase,
)
from app.core.domain.models.zone.enums.schedule_change_cause import ScheduleChangeCause
from app.core.domain.models.zone.enums.schedule_change_kind import ScheduleChangeKind
from app.core.ports.contracts.zone import ZoneScheduleChangeView

NOW = datetime(2026, 8, 21, 9, 0, 0, tzinfo=timezone.utc)
STORE_ID = uuid4()
ZONE_ID = uuid4()


class FakeZoneScheduleChangeQueries:
    """조회 포트 대역 — **행만 준다.** keyset 은 흉내 안 낸다.

    그 충실도는 계약 테스트와 통합 테스트가 잰다. 여기서 재는 것은 유즈케이스가 인자를
    어떻게 세워 넘기고 받은 것을 어떻게 자르는가다.
    """

    def __init__(self, views: list[ZoneScheduleChangeView]):
        self.views = views
        self.calls: list[dict] = []

    def list_changes(self, **kwargs) -> list[ZoneScheduleChangeView]:
        self.calls.append(kwargs)
        return self.views[: kwargs["limit"]]


def _view(index: int, *, zone_name: str | None = "1층 홀") -> ZoneScheduleChangeView:
    """추적 목록 한 줄의 투영 — 값만 바뀐 줄이라 좌표 두 벌이 같다(`UPDATED`)."""
    return ZoneScheduleChangeView(
        id=UUID(int=index),
        group_id=UUID(int=1000 + index),
        zone_id=ZONE_ID if zone_name is not None else None,
        zone_name=zone_name,
        before_iso_weekday=1,
        before_at=time(7, 0),
        after_iso_weekday=1,
        after_at=time(7, 0),
        kind=ScheduleChangeKind.UPDATED,
        before_c=23,
        after_c=24,
        cause=ScheduleChangeCause.FEEDBACK,
        actor_member_id=None,
        actor_name=None,
        created_at=NOW - timedelta(minutes=index),
    )


def _usecase(count: int):
    queries = FakeZoneScheduleChangeQueries([_view(index) for index in range(count)])
    return queries, ListZoneScheduleChangesUsecase(queries)


def test_한_개_더_청해_다음_페이지를_판정한다():
    queries, usecase = _usecase(5)

    usecase.execute(store_id=STORE_ID, limit=2, cursor=None)

    assert queries.calls[0]["limit"] == 3
    assert queries.calls[0]["store_id"] == STORE_ID
    assert queries.calls[0]["after"] is None


def test_여분_행은_응답에서_잘린다():
    """안 자르면 응답이 `limit` 을 넘어 화면의 페이지 크기 가정이 깨진다."""
    _, usecase = _usecase(5)

    page = usecase.execute(store_id=STORE_ID, limit=2, cursor=None)

    assert len(page.items) == 2
    assert page.next_cursor is not None


def test_마지막_페이지는_커서를_안_싣는다():
    """항상 실으면 화면이 끝난 뒤에도 다음 페이지를 계속 청한다."""
    _, usecase = _usecase(2)

    page = usecase.execute(store_id=STORE_ID, limit=2, cursor=None)

    assert len(page.items) == 2
    assert page.next_cursor is None


def test_빈_목록도_정상이다():
    _, usecase = _usecase(0)

    page = usecase.execute(store_id=STORE_ID, limit=10, cursor=None)

    assert page.items == []
    assert page.next_cursor is None


def test_커서가_정렬_키로_왕복한다():
    """동점 키(`id`)까지 실려야 한 묶음이 같은 시각을 갖는 이 표에서 페이지가 성립한다."""
    queries, usecase = _usecase(5)
    first = usecase.execute(store_id=STORE_ID, limit=2, cursor=None)

    usecase.execute(store_id=STORE_ID, limit=2, cursor=first.next_cursor)

    assert queries.calls[1]["after"] == (_view(1).created_at, _view(1).id)


def test_투영이_화면_모양으로_옮겨진다():
    _, usecase = _usecase(1)

    page = usecase.execute(store_id=STORE_ID, limit=10, cursor=None)

    item = page.items[0]
    assert (item.kind, item.cause) == (ScheduleChangeKind.UPDATED, ScheduleChangeCause.FEEDBACK)
    assert (item.before_c, item.after_c) == (23, 24)
    assert (item.before_iso_weekday, item.before_at) == (1, time(7, 0))
    assert (item.after_iso_weekday, item.after_at) == (1, time(7, 0))


def test_옮겨진_줄은_좌표_두_벌이_그대로_실린다():
    """한 벌만 옮기면 화면이 *"어디서 어디로"* 를 못 그린다 — 옮긴 자리가 사라진다."""
    moved = _view(0).model_copy(update={"after_at": time(6, 50), "kind": ScheduleChangeKind.MOVED})
    usecase = ListZoneScheduleChangesUsecase(FakeZoneScheduleChangeQueries([moved]))

    page = usecase.execute(store_id=STORE_ID, limit=10, cursor=None)

    item = page.items[0]
    assert (item.before_iso_weekday, item.before_at) == (1, time(7, 0))
    assert (item.after_iso_weekday, item.after_at) == (1, time(6, 50))
    assert item.kind is ScheduleChangeKind.MOVED


def test_생성된_줄은_전_좌표가_빈_채로_실린다():
    """빈 `before_*` 가 곧 *"없던 자리에 전환점이 섰다"* 다 — 채워 넣으면 거짓이 된다."""
    created = _view(0).model_copy(
        update={
            "before_iso_weekday": None,
            "before_at": None,
            "before_c": None,
            "kind": ScheduleChangeKind.CREATED,
        }
    )
    usecase = ListZoneScheduleChangesUsecase(FakeZoneScheduleChangeQueries([created]))

    page = usecase.execute(store_id=STORE_ID, limit=10, cursor=None)

    item = page.items[0]
    assert (item.before_iso_weekday, item.before_at, item.before_c) == (None, None, None)
    assert (item.after_iso_weekday, item.after_at) == (1, time(7, 0))
    assert item.kind is ScheduleChangeKind.CREATED


def test_존이_지워진_이력도_목록에_뜬다():
    """빼면 *"존을 지웠더니 그 존을 고친 기록이 통째로 사라졌다"* 가 된다."""
    queries = FakeZoneScheduleChangeQueries([_view(0, zone_name=None)])
    usecase = ListZoneScheduleChangesUsecase(queries)

    page = usecase.execute(store_id=STORE_ID, limit=10, cursor=None)

    assert len(page.items) == 1
    assert (page.items[0].zone_id, page.items[0].zone_name) == (None, None)


def test_손상된_커서는_400_으로_접힌다():
    _, usecase = _usecase(3)

    with pytest.raises(AppException) as error:
        usecase.execute(store_id=STORE_ID, limit=2, cursor="not-a-cursor")

    assert error.value.error_code is ZoneErrorCode.INVALID_ZONE_SCHEDULE_CHANGES_CURSOR


def test_동점_키가_uuid_가_아니면_400_으로_접힌다():
    """코덱은 `temporal` 만 되돌린다 — 남은 문자열을 세우다 터지면 무번역 500 이 나간다."""
    _, usecase = _usecase(3)
    forged = ZONE_SCHEDULE_CHANGES_CURSOR.encode(created_at=NOW.isoformat(), id="not-a-uuid")

    with pytest.raises(AppException) as error:
        usecase.execute(store_id=STORE_ID, limit=2, cursor=forged)

    assert error.value.error_code is ZoneErrorCode.INVALID_ZONE_SCHEDULE_CHANGES_CURSOR
