"""이력 조회 슬롯의 **시그니처**와 발행 SQL, 그리고 조립 규칙을 계약으로 재는 래칫.

거울: tests/unit/test_zone_schedule_change_repository_contract.py(정본 쪽).
조회 갈래에만 있는 항목이 셋이다.

- **조인 둘이 왼쪽이다.** 안쪽 조인으로 바꿔도 대부분의 실 DB 픽스처에서는 결과가 같아
  조용히 지나간다 — 갈리는 것은 존이 지워진 이력과 시스템이 만든 이력뿐이고, 그 둘이
  이 표를 세운 이유다. 조인 방향을 문장에서 못박는다.
- **경계가 조인이 아니라 이 표의 컬럼이다.** `zones` 를 지나 걸면 존이 지워진 이력이
  경계 밖으로 밀려나 목록에서 사라진다(`zone_id` 가 NULL 이라 조인이 매장을 못 준다).
- **정렬 튜플과 keyset 튜플이 같다.** 둘 중 하나만 바꾸면 페이지 경계에서 행이 겹치거나
  빠지는데, 그 증상은 페이지 둘을 이어 붙여 봐야 보인다 — 한 번의 호출로는 안 보인다.
"""

import inspect
from datetime import datetime, time, timedelta, timezone
from uuid import UUID

import pytest
from sqlalchemy.dialects import postgresql

from app.core.adapters.outbound.persistence.queries.postgres_zone_schedule_change_queries import (
    PostgresZoneScheduleChangeQueries,
)
from app.core.domain.models.zone.enums.schedule_change_cause import ScheduleChangeCause
from app.core.domain.models.zone.enums.schedule_change_kind import ScheduleChangeKind
from app.core.ports.contracts.zone import ZoneScheduleChangeView
from app.core.ports.queries.zone_schedule_change_queries import ZoneScheduleChangeQueries


STORE_ID = UUID("019702ff-0000-7000-8000-0000000000a1")
ZONE_ID = UUID("019702ff-0000-7000-8000-0000000000b1")
GROUP_ID = UUID("019702ff-0000-7000-8000-0000000000d1")
ROW_ID = UUID("019702ff-0000-7000-8000-0000000000e1")
ORPHAN_ID = UUID("019702ff-0000-7000-8000-0000000000e2")
MEMBER_ID = UUID("019702ff-0000-7000-8000-0000000000f1")
NOW = datetime(2026, 8, 21, 12, 0, tzinfo=timezone.utc)

# 기본(generic) 방언은 이 문장의 튜플 비교를 다르게 그린다 — 재는 대상이 아니라 도구가
# 먼저 어긋난다.
_DIALECT = postgresql.dialect()


def _row(
    *,
    row_id: UUID = ROW_ID,
    zone_id: UUID | None = ZONE_ID,
    zone_name: str | None = "홀",
    actor_member_id: UUID | None = MEMBER_ID,
    actor_name: str | None = "김사장",
    created_at: datetime = NOW,
) -> dict:
    """조인까지 끝난 한 줄의 대역.

    좌표가 **전·후 두 벌**이다. 기본은 값만 바뀐 줄이라 두 벌이 같다(`UPDATED`) — 옮겨진
    줄은 아래 `TestTheProjectionCarriesBothNames` 가 직접 세운다.
    """
    return {
        "id": row_id,
        "group_id": GROUP_ID,
        "zone_id": zone_id,
        "zone_name": zone_name,
        "before_iso_weekday": 1,
        "before_at": time(7, 0),
        "after_iso_weekday": 1,
        "after_at": time(7, 0),
        "kind": ScheduleChangeKind.UPDATED.value,
        "before_c": 23,
        "after_c": 24,
        "cause": ScheduleChangeCause.FEEDBACK.value,
        "actor_member_id": actor_member_id,
        "actor_name": actor_name,
        "created_at": created_at,
    }


class _Rows:
    def __init__(self, rows: list[dict]) -> None:
        self.rows = rows

    def mappings(self) -> "_Rows":
        return self

    def all(self) -> list[dict]:
        return self.rows


class _RecordingSession:
    """실행하지 않고 받아 적기만 하는 세션."""

    def __init__(self, statements: list[str], compiled: list, rows: list[dict]) -> None:
        self.statements = statements
        self.compiled = compiled
        self.rows = rows

    def execute(self, statement, params=None) -> _Rows:
        compiled = statement.compile(dialect=_DIALECT)
        self.statements.append(" ".join(str(compiled).split()))
        self.compiled.append(compiled)
        return _Rows(self.rows)

    def __enter__(self) -> "_RecordingSession":
        return self

    def __exit__(self, *exc) -> bool:
        return False


class _RecordingSessionFactory:
    def __init__(self, rows: list[dict] | None = None):
        self.statements: list[str] = []
        self.compiled: list = []
        self.opened: list[_RecordingSession] = []
        self.rows = rows or []

    def __call__(self) -> _RecordingSession:
        session = _RecordingSession(self.statements, self.compiled, self.rows)
        self.opened.append(session)
        return session


def _queries(
    rows: list[dict] | None = None,
) -> tuple[PostgresZoneScheduleChangeQueries, _RecordingSessionFactory]:
    factory = _RecordingSessionFactory(rows)
    return PostgresZoneScheduleChangeQueries(factory), factory


_ALL_SLOTS = ["list_changes"]


class TestSlotSetIsExactlyTheContract:
    def test_port_declares_exactly_the_slots_we_opened(self):
        assert frozenset(getattr(ZoneScheduleChangeQueries, "__protocol_attrs__")) == frozenset(_ALL_SLOTS)

    def test_adapter_public_methods_equal_the_port_slots(self):
        public = frozenset(
            name
            for name in dir(PostgresZoneScheduleChangeQueries)
            if not name.startswith("_") and callable(getattr(PostgresZoneScheduleChangeQueries, name, None))
        )
        assert public == frozenset(_ALL_SLOTS)

    def test_slot_is_defined_by_the_adapter_itself(self):
        """포트에서 이름을 바꾸고 어댑터에서 안 바꾸면 상속된 `...` 이 None 을 조용히 낸다."""
        assert "list_changes" in PostgresZoneScheduleChangeQueries.__dict__

    def test_the_adapter_satisfies_the_port(self):
        queries, _ = _queries()
        assert isinstance(queries, ZoneScheduleChangeQueries)

    def test_the_history_queries_are_not_folded_into_the_zone_queries(self):
        """**기존 `ZoneQueries` 에 안 얹는다** — 그 파일이 근거를 적어 뒀다.

        *"import-linter 독립성 계약이 파일 단위"* 라, 축을 얹으면 계약 노드 하나가 존 조회와
        이력 조회를 함께 뜻하게 되고 둘 사이 교차가 검출 밖으로 나간다.
        """
        from app.core.ports.queries.zone_queries import ZoneQueries

        assert not hasattr(ZoneQueries, "list_changes")
        assert not hasattr(ZoneScheduleChangeQueries, "find_zones_with_aircons")


class TestTheBoundaryComesFirstAndIsKeywordOnly:
    @pytest.mark.parametrize("owner", [ZoneScheduleChangeQueries, PostgresZoneScheduleChangeQueries])
    def test_arguments_are_keyword_only_without_defaults(self, owner):
        parameters = inspect.signature(owner.list_changes).parameters
        assert [n for n in parameters if n != "self"] == ["store_id", "limit", "after"]
        for name in ("store_id", "limit", "after"):
            param = parameters[name]
            assert param.kind is inspect.Parameter.KEYWORD_ONLY
            assert param.default is inspect.Parameter.empty, (
                f"{name} 에 기본값이 생기면 경계나 상한을 빠뜨린 호출이 문법적으로 가능해진다"
            )

    def test_calling_without_the_boundary_is_a_runtime_error(self):
        """정적 타입체커가 없으므로 실제 강제력은 런타임 TypeError 다."""
        queries, _ = _queries()
        with pytest.raises(TypeError):
            queries.list_changes(limit=20, after=None)


class TestEmittedStatementMatchesTheContract:
    def test_the_history_table_is_the_subject_and_carries_the_store_predicate(self):
        queries, factory = _queries([_row()])
        queries.list_changes(store_id=STORE_ID, limit=20, after=None)
        assert len(factory.statements) == 1, f"문장이 하나가 아니다 — {factory.statements}"
        statement = factory.statements[0]
        assert "FROM zone_schedule_changes" in statement
        assert "zone_schedule_changes.store_id = " in statement, (
            "경계 술어가 없으면 남의 매장 이력이 딸려 나온다"
        )
        assert "zones.store_id" not in statement, (
            "경계를 `zones` 조인으로 걸면 존이 지워진 이력이 목록에서 사라진다"
        )
        assert STORE_ID in set(factory.compiled[0].params.values())

    def test_both_coordinates_are_selected(self):
        """좌표 네 칸이 다 실려야 한다 — 대역 행으로는 못 잡는 자리라 문장에서 잰다.

        위 투영 테스트는 `_row()` 가 주는 dict 를 그대로 세우므로, SELECT 에서 칸 하나가
        빠져도 초록이다. 빠진 채 프로덕션에 나가면 그 칸은 실 DB 행에 없어 `KeyError` 가
        되고, 추적 목록이 통째로 500 이 된다.
        """
        queries, factory = _queries([_row()])
        queries.list_changes(store_id=STORE_ID, limit=20, after=None)
        statement = factory.statements[0]
        for column in ("before_iso_weekday", "before_at", "after_iso_weekday", "after_at"):
            assert f"zone_schedule_changes.{column}" in statement, (
                f"`{column}` 이 SELECT 에 없다 — 투영이 그 칸을 못 세운다"
            )

    def test_both_joins_are_left_joins(self):
        """존이 지워진 이력도, 누른 사람이 없는 이력도 목록에 뜬다."""
        queries, factory = _queries([_row()])
        queries.list_changes(store_id=STORE_ID, limit=20, after=None)
        statement = factory.statements[0]
        assert "LEFT OUTER JOIN zones" in statement, (
            "안쪽 조인이면 존이 지워진 이력이 통째로 사라진다 — 이력을 남긴 이유가 무너진다"
        )
        assert "LEFT OUTER JOIN members" in statement, "안쪽 조인이면 이관·시스템이 만든 이력이 사라진다"

    def test_the_sort_is_newest_first_with_a_tiebreak(self):
        """한 묶음의 행이 전부 같은 시각이라 동점 키가 **필수**다."""
        queries, factory = _queries([_row()])
        queries.list_changes(store_id=STORE_ID, limit=20, after=None)
        statement = factory.statements[0]
        assert "ORDER BY zone_schedule_changes.created_at DESC, zone_schedule_changes.id DESC" in statement, (
            "정렬이 바뀌면 아래 keyset 술어가 조용히 어긋난다"
        )
        assert "LIMIT" in statement

    def test_the_first_page_has_no_keyset_predicate(self):
        queries, factory = _queries([_row()])
        queries.list_changes(store_id=STORE_ID, limit=20, after=None)
        assert "created_at, zone_schedule_changes.id) <" not in factory.statements[0]

    def test_the_next_page_compares_the_same_tuple_as_the_sort(self):
        """정렬 튜플과 keyset 튜플이 같은 두 칸·같은 방향이라 비교가 한 줄로 닫힌다."""
        queries, factory = _queries([_row()])
        queries.list_changes(store_id=STORE_ID, limit=20, after=(NOW, ROW_ID))
        statement = factory.statements[0]
        assert "(zone_schedule_changes.created_at, zone_schedule_changes.id) <" in statement, (
            f"keyset 술어가 정렬 튜플과 다르다 — {statement}"
        )
        params = set(factory.compiled[0].params.values())
        assert NOW in params and ROW_ID in params

    def test_everything_reads_from_one_session(self):
        queries, factory = _queries([_row()])
        queries.list_changes(store_id=STORE_ID, limit=20, after=None)
        assert len(factory.opened) == 1

    def test_a_store_without_history_is_an_empty_list(self):
        """매장이 없어도 빈 목록이다 — 존재 판정은 이 슬롯의 일이 아니다."""
        queries, _ = _queries()
        assert queries.list_changes(store_id=STORE_ID, limit=20, after=None) == []


class TestTheProjectionCarriesBothNames:
    def test_a_row_carries_the_zone_and_actor_names(self):
        queries, _ = _queries([_row()])
        [view] = queries.list_changes(store_id=STORE_ID, limit=20, after=None)
        assert isinstance(view, ZoneScheduleChangeView)
        assert view.zone_name == "홀"
        assert view.actor_name == "김사장"
        assert view.kind is ScheduleChangeKind.UPDATED
        assert view.cause is ScheduleChangeCause.FEEDBACK
        assert (view.before_c, view.after_c) == (23, 24)
        assert view.group_id == GROUP_ID

    def test_a_row_carries_both_coordinates(self):
        """좌표 네 칸이 그대로 투영에 실린다 — 화면이 *"어디서 어디로"* 를 그리는 재료다.

        한 벌만 실으면 옮겨진 줄이 *"07:00 을 고쳤다"* 로 보이고, 사장님이 시간표 화면과
        대조할 때 옮겨진 자리(06:50)가 어디서도 안 나온다.
        """
        moved = _row()
        moved["after_at"] = time(6, 50)
        moved["kind"] = ScheduleChangeKind.MOVED.value
        queries, _ = _queries([moved])

        [view] = queries.list_changes(store_id=STORE_ID, limit=20, after=None)

        assert (view.before_iso_weekday, view.before_at) == (1, time(7, 0))
        assert (view.after_iso_weekday, view.after_at) == (1, time(6, 50))
        assert view.kind is ScheduleChangeKind.MOVED

    def test_a_created_row_has_no_before_coordinate(self):
        """생성 줄은 `before_*` 가 통째로 빈다 — 그 빈 칸이 곧 *"없던 자리에 섰다"* 다."""
        created = _row()
        created["before_iso_weekday"] = None
        created["before_at"] = None
        created["before_c"] = None
        created["kind"] = ScheduleChangeKind.CREATED.value
        queries, _ = _queries([created])

        [view] = queries.list_changes(store_id=STORE_ID, limit=20, after=None)

        assert (view.before_iso_weekday, view.before_at) == (None, None)
        assert (view.after_iso_weekday, view.after_at) == (1, time(7, 0))
        assert view.kind is ScheduleChangeKind.CREATED

    def test_history_of_a_deleted_zone_still_comes_out_without_a_name(self):
        """존이 지워지면 귀속이 풀린다 — 그때도 줄이 남는 것이 이 표의 목적이다."""
        queries, _ = _queries([_row(row_id=ORPHAN_ID, zone_id=None, zone_name=None)])
        [view] = queries.list_changes(store_id=STORE_ID, limit=20, after=None)
        assert view.zone_id is None
        assert view.zone_name is None

    def test_a_row_without_an_actor_keeps_its_place(self):
        """이관·시스템이 만든 행에는 누른 사람이 없다 — 이름을 지어 넣지 않는다."""
        queries, _ = _queries([_row(actor_member_id=None, actor_name=None)])
        [view] = queries.list_changes(store_id=STORE_ID, limit=20, after=None)
        assert view.actor_member_id is None
        assert view.actor_name is None

    def test_the_row_order_is_preserved(self):
        """정렬은 SQL 이 진다 — 파이썬에서 다시 정렬하면 두 자리가 갈린다."""
        older = _row(row_id=ORPHAN_ID, created_at=NOW - timedelta(hours=1))
        queries, _ = _queries([_row(), older])
        views = queries.list_changes(store_id=STORE_ID, limit=20, after=None)
        assert [view.id for view in views] == [ROW_ID, ORPHAN_ID]
