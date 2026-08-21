"""존 모드 조회 슬롯의 **시그니처**와 발행 SQL, 그리고 조립 규칙을 계약으로 재는 래칫.

거울: tests/unit/test_zone_operation_mode_repository_contract.py(정본 쪽).
조회 갈래에만 있는 항목이 셋이다.

- **`DISTINCT ON` 이 N+1 을 접는 장치다.** 존마다 문장을 내는 구현으로 되돌아가도 결과는
  같아서 실 DB 테스트로는 안 보인다 — 문장 수와 그 모양을 여기서 못박는다.
- **정렬 방향 둘이 반대다.** *"지금 모드"* 는 가장 늦은 것, *"다음 전환"* 은 가장 이른
  것이다. `DISTINCT ON` 에서 정렬은 취향이 아니라 **어느 행이 남는가**라, 방향 하나가
  틀리면 화면이 어제의 모드를 그린다.
- **지시가 없는 존이 목록에서 안 빠진다.** 조인 안쪽을 주어로 삼는 구현으로 바뀌면 그 존이
  통째로 사라지고, 그러면 화면이 *"모드를 모르는 존"* 과 *"자동으로 도는 존"* 을 구분하지
  못한다.
"""

import inspect
from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest
from sqlalchemy.dialects import postgresql

from app.core.adapters.outbound.persistence.queries.postgres_zone_mode_queries import (
    PostgresZoneModeQueries,
)
from app.core.domain.models.zone.enums.operation_mode import OperationMode
from app.core.ports.contracts.zone import ZoneWithModeView
from app.core.ports.queries.zone_mode_queries import ZoneModeQueries


STORE_ID = UUID("019702ff-0000-7000-8000-0000000000a1")
ZONE_ID = UUID("019702ff-0000-7000-8000-0000000000b1")
QUIET_ZONE_ID = UUID("019702ff-0000-7000-8000-0000000000b2")
NOW = datetime(2026, 8, 21, 12, 0, tzinfo=timezone.utc)
RETURN_AT = NOW + timedelta(hours=8)

# `DISTINCT ON` 은 Postgres 방언에서만 그려진다 — 기본 방언으로 컴파일하면 재는 대상이
# 아니라 도구가 먼저 터진다.
_DIALECT = postgresql.dialect()


class _Rows:
    def __init__(self, rows: list[dict]) -> None:
        self.rows = rows

    def mappings(self) -> "_Rows":
        return self

    def all(self) -> list[dict]:
        return self.rows


class _RecordingSession:
    """실행하지 않고 받아 적기만 하는 세션 — 문장별 결과는 미리 심어 둔다."""

    def __init__(self, statements: list[str], compiled: list, results: list[list[dict]]) -> None:
        self.statements = statements
        self.compiled = compiled
        self.results = results

    def execute(self, statement, params=None) -> _Rows:
        compiled = statement.compile(dialect=_DIALECT)
        self.statements.append(" ".join(str(compiled).split()))
        self.compiled.append(compiled)
        index = len(self.statements) - 1
        return _Rows(self.results[index] if index < len(self.results) else [])

    def __enter__(self) -> "_RecordingSession":
        return self

    def __exit__(self, *exc) -> bool:
        return False


class _RecordingSessionFactory:
    def __init__(self, results: list[list[dict]] | None = None):
        self.statements: list[str] = []
        self.compiled: list = []
        self.opened: list[_RecordingSession] = []
        self.results = results or []

    def __call__(self) -> _RecordingSession:
        session = _RecordingSession(self.statements, self.compiled, self.results)
        self.opened.append(session)
        return session


def _queries(results: list[list[dict]] | None = None):
    factory = _RecordingSessionFactory(results)
    return PostgresZoneModeQueries(factory), factory


# 존 둘 — 하나는 지시가 있고 하나는 없다. 후자가 "목록에서 안 빠진다" 를 재는 재료다.
_ZONE_ROWS = [{"id": ZONE_ID, "name": "홀"}, {"id": QUIET_ZONE_ID, "name": "주방"}]


_ALL_SLOTS = ["find_modes_by_store"]


class TestSlotSetIsExactlyTheContract:
    def test_port_declares_exactly_the_slots_we_opened(self):
        assert frozenset(getattr(ZoneModeQueries, "__protocol_attrs__")) == frozenset(_ALL_SLOTS)

    def test_adapter_public_methods_equal_the_port_slots(self):
        public = frozenset(
            name
            for name in dir(PostgresZoneModeQueries)
            if not name.startswith("_") and callable(getattr(PostgresZoneModeQueries, name, None))
        )
        assert public == frozenset(_ALL_SLOTS)

    def test_slot_is_defined_by_the_adapter_itself(self):
        """포트에서 이름을 바꾸고 어댑터에서 안 바꾸면 상속된 `...` 이 None 을 조용히 낸다."""
        assert "find_modes_by_store" in PostgresZoneModeQueries.__dict__

    def test_the_adapter_satisfies_the_port(self):
        queries, _ = _queries()
        assert isinstance(queries, ZoneModeQueries)

    def test_the_mode_queries_are_not_folded_into_the_zone_queries(self):
        """**기존 `ZoneQueries` 에 안 얹는다** — 그 파일이 근거를 적어 뒀다.

        *"import-linter 독립성 계약이 파일 단위"* 라, 축을 얹으면 계약 노드 하나가 존 조회와
        모드 조회를 함께 뜻하게 되고 둘 사이 교차가 검출 밖으로 나간다.
        """
        from app.core.ports.queries.zone_queries import ZoneQueries

        assert not hasattr(ZoneQueries, "find_modes_by_store")
        assert not hasattr(ZoneModeQueries, "find_zones_with_aircons")


class TestTheBoundaryComesFirstAndIsKeywordOnly:
    @pytest.mark.parametrize("owner", [ZoneModeQueries, PostgresZoneModeQueries])
    def test_arguments_are_keyword_only_without_defaults(self, owner):
        parameters = inspect.signature(owner.find_modes_by_store).parameters
        assert [n for n in parameters if n != "self"] == ["store_id", "now"]
        for name in ("store_id", "now"):
            param = parameters[name]
            assert param.kind is inspect.Parameter.KEYWORD_ONLY
            assert param.default is inspect.Parameter.empty, (
                f"{name} 에 기본값이 생기면 경계나 판정 시각을 빠뜨린 호출이 문법적으로 가능해진다"
            )

    def test_calling_without_the_boundary_is_a_runtime_error(self):
        """정적 타입체커가 없으므로 실제 강제력은 런타임 TypeError 다."""
        queries, _ = _queries()
        with pytest.raises(TypeError):
            queries.find_modes_by_store(now=NOW)


class TestEmittedStatementsMatchTheContract:
    def test_the_zone_list_is_the_subject_and_carries_the_store_predicate(self):
        queries, factory = _queries([_ZONE_ROWS])
        queries.find_modes_by_store(store_id=STORE_ID, now=NOW)
        listing = factory.statements[0]
        assert listing.startswith("SELECT")
        assert "FROM zones" in listing
        assert "zones.store_id = " in listing, "매장 술어가 없으면 남의 매장 존이 딸려 나온다"
        assert "ORDER BY zones.created_at" in listing, (
            "형제 조회 포트와 같은 차례라야 두 화면이 같은 매장의 존을 다르게 그리지 않는다"
        )
        assert STORE_ID in set(factory.compiled[0].params.values())

    def test_no_directive_query_is_emitted_when_the_store_has_no_zones(self):
        """존이 없으면(매장이 없어도 마찬가지) 뒤 문장이 안 나간다."""
        queries, factory = _queries([[]])
        assert queries.find_modes_by_store(store_id=STORE_ID, now=NOW) == []
        assert len(factory.statements) == 1

    def test_the_current_mode_is_one_distinct_on_statement(self):
        """존 N개의 현재 모드가 문장 **하나**다 — 존마다 `LIMIT 1` 을 돌면 N+1 이다."""
        queries, factory = _queries([_ZONE_ROWS])
        queries.find_modes_by_store(store_id=STORE_ID, now=NOW)
        assert len(factory.statements) == 3, f"문장이 셋이 아니다 — {factory.statements}"
        current = factory.statements[1]
        assert current.startswith("SELECT DISTINCT ON (zone_operation_modes.zone_id)")
        assert "zone_operation_modes.cancelled_at IS NULL" in current
        assert "zone_operation_modes.effective_at <= " in current
        assert "ORDER BY zone_operation_modes.zone_id, zone_operation_modes.effective_at DESC" in current, (
            "정렬 방향이 뒤집히면 존마다 가장 이른 지시가 남아 화면이 어제의 모드를 그린다"
        )

    def test_the_next_switch_is_the_earliest_future_directive(self):
        """*"20:00 까지"* 는 미래 지시 중 가장 **이른** 것이다 — 정렬 방향이 위와 반대다."""
        queries, factory = _queries([_ZONE_ROWS])
        queries.find_modes_by_store(store_id=STORE_ID, now=NOW)
        upcoming = factory.statements[2]
        assert upcoming.startswith("SELECT DISTINCT ON (zone_operation_modes.zone_id)")
        assert "zone_operation_modes.cancelled_at IS NULL" in upcoming
        assert "zone_operation_modes.effective_at > " in upcoming
        assert "ORDER BY zone_operation_modes.zone_id, zone_operation_modes.effective_at" in upcoming
        assert "effective_at DESC" not in upcoming, "가장 늦은 미래 지시를 잡으면 그건 다음 전환이 아니다"

    def test_the_directive_queries_are_bounded_by_the_zone_list(self):
        """지시 조회의 술어가 앞서 읽은 존 목록이다 — 매장 밖 존의 지시가 섞이지 않는다."""
        queries, factory = _queries([_ZONE_ROWS])
        queries.find_modes_by_store(store_id=STORE_ID, now=NOW)
        for statement in factory.statements[1:]:
            assert "zone_operation_modes.zone_id IN " in statement

    def test_everything_reads_from_one_session(self):
        queries, factory = _queries([_ZONE_ROWS])
        queries.find_modes_by_store(store_id=STORE_ID, now=NOW)
        assert len(factory.opened) == 1


class TestTheProjectionIsAssembledForEveryZone:
    """조립 규칙 — 존이 주어이고, 지시가 없는 존의 답은 `AUTO` 다."""

    def _result(self) -> list[ZoneWithModeView]:
        queries, _ = _queries(
            [
                _ZONE_ROWS,
                [{"zone_id": ZONE_ID, "mode": OperationMode.MANUAL.value, "effective_at": NOW}],
                [{"zone_id": ZONE_ID, "effective_at": RETURN_AT}],
            ]
        )
        return queries.find_modes_by_store(store_id=STORE_ID, now=NOW)

    def test_a_zone_without_any_directive_is_still_listed_as_auto(self):
        """행 0개가 정상 상태다 — 존이 태어나면 그 모양이고, 그때 답은 `AUTO` 다.

        기본값의 정본은 도메인(`zone_mode_service.resolve_mode`)이고 이 구현이 같은 규칙을
        쓴다. 목록에서 빼면 화면이 *"모드를 모르는 존"* 과 *"자동인 존"* 을 못 가른다.
        """
        quiet = next(view for view in self._result() if view.zone_id == QUIET_ZONE_ID)
        assert quiet.mode is OperationMode.AUTO
        assert quiet.effective_at is None, "지시가 없는 존에 시작점을 지어 넣었다"
        assert quiet.until is None

    def test_the_directed_zone_carries_its_mode_and_both_timestamps(self):
        """*"20:00 까지 수동"* 을 그리는 데 필요한 것 셋이 한 줄에 실린다."""
        hall = next(view for view in self._result() if view.zone_id == ZONE_ID)
        assert hall.zone_name == "홀"
        assert hall.mode is OperationMode.MANUAL
        assert hall.effective_at == NOW
        assert hall.until == RETURN_AT

    def test_the_zone_order_is_preserved(self):
        """존 목록의 차례가 곧 결과의 차례다 — 지시 유무로 순서가 갈리지 않는다."""
        assert [view.zone_id for view in self._result()] == [ZONE_ID, QUIET_ZONE_ID]
