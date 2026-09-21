"""시간표 변경 이력 슬롯의 **시그니처 자체**와 발행 SQL 을 계약으로 재는 래칫.

CI 에 정적 타입체커가 없다(dev 의존성 = pytest·pytest-asyncio·import-linter·ruff).
그래서 타입 힌트는 문서일 뿐이고, 계약을 실제로 지키는 것은 **키워드 전용 + 기본값 부재 →
런타임 TypeError** 와, 아래 `_RecordingSessionFactory` 가 읽어내는 **발행된 SQL** 이다.

거울: tests/unit/test_zone_schedule_change_queries_contract.py(조회 갈래).
이력 축에만 있는 항목이 넷이다.

- **묶음이 INSERT 하나다.** 행마다 왕복하는 구현으로 되돌아가도 결과는 같아서 실 DB
  테스트로는 안 보인다 — 중간에 터졌을 때만 갈리고(묶음이 반쯤 남는다), 그때 되돌리기는
  형제 행 일부만 무른다. 문장 수와 그 모양을 여기서 못박는다.
- **`created_at` 이 INSERT 에 없다.** 한 묶음의 행이 같은 시각을 갖는 성질 위에 *"마지막
  묶음"* 판정과 추적 목록의 정렬이 선다. 앱이 행마다 시각을 지어 넣기 시작하면 그 성질이
  호출부의 성실함에 매달리고, 어긋난 날의 증상은 예외가 아니라 **엉뚱한 묶음이 물리는 것**
  이다.
- **경계가 슬롯마다 다르다.** `find_by_group` 에만 `store_id` 가 있다 — 실수가 아니라
  결정이라, 그 비대칭을 아래에서 명시로 잰다(근거는 포트 docstring).
- **`update`·`delete` 슬롯이 없다.** 이력은 낸 뒤로 안 바뀌고, `delete` 가 열려 있으면
  다음 사람이 *"되돌렸으니 원본을 지운다"* 로 집어든다 — 그러면 같은 묶음이 두 번 물린다.

NOTE 2026-08-24 에 이력 행의 좌표가 **전·후 두 벌**이 됐다. 여기 대역 행이 그 넷을 다 들고,
묶음 안의 정렬이 `coalesce(after, before)` 인 것도 아래에서 잰다 — 한 벌만 보고 정렬하면
생성·삭제 갈래가 NULL 로 몰린다.
"""

import inspect
from datetime import datetime, time, timezone
from uuid import UUID

import pytest
from sqlalchemy.dialects import postgresql

from app.core.adapters.outbound.persistence.repositories.postgres_zone_schedule_change_repository import (
    PostgresZoneScheduleChangeRepository,
)
from app.core.adapters.outbound.persistence.write_tx import write_tx
from app.core.domain.models.zone.enums.schedule_change_cause import ScheduleChangeCause
from app.core.domain.models.zone.enums.schedule_change_kind import ScheduleChangeKind
from app.core.domain.models.zone.schedule_change import ZoneScheduleChange
from app.core.ports.repositories.zone_schedule_change_repository import (
    ZoneScheduleChangeRepository,
)


STORE_ID = UUID("019702ff-0000-7000-8000-0000000000a1")
ZONE_ID = UUID("019702ff-0000-7000-8000-0000000000b1")
GROUP_ID = UUID("019702ff-0000-7000-8000-0000000000d1")
ROW_ID = UUID("019702ff-0000-7000-8000-0000000000e1")
SIBLING_ID = UUID("019702ff-0000-7000-8000-0000000000e2")
MEMBER_ID = UUID("019702ff-0000-7000-8000-0000000000f1")
NOW = datetime(2026, 8, 21, 12, 0, tzinfo=timezone.utc)

# 대역 세션이 문장을 문자열로 남길 때 쓰는 방언. 기본(generic) 방언은 `RETURNING` 을
# 못 그려서, 재는 대상이 아니라 도구가 먼저 터진다.
_DIALECT = postgresql.dialect()


def _row(*, row_id: UUID = ROW_ID, iso_weekday: int = 1, at: time = time(7, 0)) -> dict:
    """저장소가 되읽는 이력 한 줄의 대역 — 저장된 모양 그대로다.

    좌표가 **전·후 두 벌**이다. 기본은 값만 바뀐 행이라 두 벌이 같은 좌표를 든다
    (`UPDATED`) — 옮겨진 행·생성·삭제는 그 자리의 테스트가 직접 세운다.
    """
    return {
        "id": row_id,
        "group_id": GROUP_ID,
        "store_id": STORE_ID,
        "zone_id": ZONE_ID,
        "before_iso_weekday": iso_weekday,
        "before_at": at,
        "after_iso_weekday": iso_weekday,
        "after_at": at,
        "kind": ScheduleChangeKind.UPDATED.value,
        "before_c": 23,
        "after_c": 24,
        "cause": ScheduleChangeCause.FEEDBACK.value,
        "actor_member_id": MEMBER_ID,
        "created_at": NOW,
    }


class _Result:
    def __init__(self, rows: list[dict]) -> None:
        self.rows = rows

    def mappings(self) -> "_Result":
        return self

    def all(self) -> list[dict]:
        return self.rows


class _RecordingSession:
    """실행하지 않고 받아 적기만 하는 세션 — 문장 문자열과 컴파일 결과를 함께 남긴다."""

    def __init__(self, statements: list[str], compiled: list, rows: list[dict]) -> None:
        self.statements = statements
        self.compiled = compiled
        self.rows = rows

    def execute(self, statement, params=None) -> _Result:
        compiled = statement.compile(dialect=_DIALECT)
        self.statements.append(" ".join(str(compiled).split()))
        # 바인딩된 **값**은 문장 문자열에 안 남는다(`%(store_id_1)s`). 값이 술어에 실제로
        # 들어갔는지는 컴파일 결과로만 보인다.
        self.compiled.append(compiled)
        return _Result(self.rows)

    def commit(self) -> None:
        pass

    def rollback(self) -> None:
        pass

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


def _repo(
    rows: list[dict] | None = None,
) -> tuple[PostgresZoneScheduleChangeRepository, _RecordingSessionFactory]:
    factory = _RecordingSessionFactory(rows)
    return PostgresZoneScheduleChangeRepository(factory), factory


def _change(
    *,
    row_id: UUID = ROW_ID,
    iso_weekday: int = 1,
    at: time = time(7, 0),
    kind: ScheduleChangeKind = ScheduleChangeKind.UPDATED,
    cause: ScheduleChangeCause = ScheduleChangeCause.FEEDBACK,
) -> ZoneScheduleChange:
    """남길 이력 한 줄 — 좌표 두 벌이 같은 값만 바뀐 행이다(`UPDATED`)."""
    return ZoneScheduleChange(
        id=row_id,
        group_id=GROUP_ID,
        store_id=STORE_ID,
        zone_id=ZONE_ID,
        before_iso_weekday=iso_weekday,
        before_at=at,
        after_iso_weekday=iso_weekday,
        after_at=at,
        kind=kind,
        before_c=23,
        after_c=24,
        cause=cause,
        actor_member_id=MEMBER_ID,
        created_at=NOW,
    )


_ALL_SLOTS = ["record", "find_by_group", "find_latest_group", "find_last_feedback_adjusted_at"]


class TestSlotSetIsExactlyTheContract:
    """포트 슬롯 집합 == 어댑터 공개 메서드 집합(**등식**).

    등식이 없으면 어댑터에 편의 메서드가 공개로 하나 늘어도 아무도 안 잡고, 그 순간
    "포트가 계약의 전부"라는 성질이 조용히 깨진다.
    """

    def test_port_declares_exactly_the_slots_we_opened(self):
        slots = frozenset(getattr(ZoneScheduleChangeRepository, "__protocol_attrs__"))
        assert slots == frozenset(_ALL_SLOTS)

    def test_adapter_public_methods_equal_the_port_slots(self):
        public = frozenset(
            name
            for name in dir(PostgresZoneScheduleChangeRepository)
            if not name.startswith("_")
            and callable(getattr(PostgresZoneScheduleChangeRepository, name, None))
        )
        assert public == frozenset(_ALL_SLOTS), (
            f"어댑터 공개 메서드가 포트 슬롯과 다르다 — 남는 것 {sorted(public - set(_ALL_SLOTS))}, "
            f"빠진 것 {sorted(set(_ALL_SLOTS) - public)}. 내부용은 `_` 접두로 둔다"
        )

    @pytest.mark.parametrize("slot", _ALL_SLOTS)
    def test_slot_is_defined_by_the_adapter_itself(self, slot):
        """Protocol 명시 상속의 함정 — 포트에서 이름을 바꾸고 어댑터에서 안 바꾸면
        **상속된 `...` 본문이 None 을 조용히 반환**하며 isinstance 검사도 통과한다."""
        assert slot in PostgresZoneScheduleChangeRepository.__dict__, (
            f"`{slot}` 이 포트에서 상속만 되고 있다 — 호출하면 None 이 조용히 돌아온다"
        )

    def test_the_adapter_satisfies_the_port(self):
        repo, _ = _repo()
        assert isinstance(repo, ZoneScheduleChangeRepository)

    def test_history_rows_have_no_update_or_delete_slot(self):
        """낸 이력은 안 바뀌고 안 지워진다 — 그 성질을 슬롯 부재로 못박는다.

        특히 `delete` 다: 열려 있으면 다음 사람이 *"확장했으니 원본을 지운다"* 로 집어들고,
        그러면 *"이 묶음은 이미 확장됐다"* 는 상태를 가질 데가 사라져 같은 묶음이 두 번
        번진다. 확장도 원본을 고치지 않고 `FEEDBACK_EXPAND` 행을 새로 남긴다.
        """
        for name in ("update", "delete", "create", "find", "find_all", "find_by", "upsert"):
            assert not hasattr(ZoneScheduleChangeRepository, name), (
                f"`{name}` 이 섰다 — 이력이 불변이라는 계약이 갈린다"
            )
            assert not hasattr(PostgresZoneScheduleChangeRepository, name)

    def test_the_history_slots_are_not_folded_into_the_schedule_port(self):
        """시간표 포트에 안 얹는다 — 두 표의 **수명이 반대**다(포트 docstring).

        전환점은 세워지고 고쳐지고 지워지는 자리이고, 이력은 한 번 저장되면 안 바뀐다. 한
        포트에 담으면 `delete` 와 `record` 가 같은 표를 뜻하는 것처럼 읽히고, 그 오해 위에서
        *"전환점을 지우면서 그 이력도 지운다"* 는 구현이 나온다.
        """
        from app.core.ports.repositories.zone_schedule_repository import ZoneScheduleRepository

        assert not hasattr(ZoneScheduleRepository, "record")
        for name in ("find_all", "create", "update", "delete"):
            assert not hasattr(ZoneScheduleChangeRepository, name), (
                f"시간표 슬롯 `{name}` 이 이력 포트에 섰다 — 두 표의 수명이 한 포트에 섞였다"
            )


class TestArgumentsAreKeywordOnlyAndTheBoundaryIsPerSlot:
    @pytest.mark.parametrize("owner", [ZoneScheduleChangeRepository, PostgresZoneScheduleChangeRepository])
    @pytest.mark.parametrize(
        "slot,names",
        [
            ("record", ["changes"]),
            ("find_by_group", ["store_id", "group_id"]),
            ("find_latest_group", ["zone_id"]),
            ("find_last_feedback_adjusted_at", ["zone_id"]),
        ],
    )
    def test_every_argument_is_keyword_only_without_a_default(self, owner, slot, names):
        parameters = inspect.signature(getattr(owner, slot)).parameters
        assert [n for n in parameters if n != "self"] == names
        for name in names:
            param = parameters[name]
            assert param.kind is inspect.Parameter.KEYWORD_ONLY, f"{slot}.{name}: 위치인자면 순서로 세게 된다"
            assert param.default is inspect.Parameter.empty, (
                f"{slot}.{name}: 기본값이 생기면 빠뜨린 호출이 통과한다"
            )

    def test_only_the_group_lookup_carries_the_store_boundary(self):
        """**비대칭이 결정이다** — 실수로 빠진 것이 아니다(포트 docstring).

        `find_by_group` 은 클라이언트가 준 묶음 id 하나가 유일한 손잡이라 경계가 빠지면 남의
        매장 이력을 읽고 되돌리는 길이 열린다. `find_latest_group` 의 손잡이는 `zone_id` 라
        존 소유 확인을 창구가 지고(형제 포트 `ZoneOperationModeRepository` 와 같은 자리),
        `record` 는 좁히는 슬롯이 아니라 저장하는 슬롯이다.

        NOTE 이 테스트가 빨개졌다면 둘 중 하나다 — 경계를 다른 슬롯으로 옮겼거나(그러면
        **맨 앞·키워드 전용**이어야 하고 어댑터가 술어를 실제로 걸어야 한다), 아니면
        `find_by_group` 의 경계가 조용히 사라졌다.
        """
        for owner in (ZoneScheduleChangeRepository, PostgresZoneScheduleChangeRepository):
            assert "store_id" in inspect.signature(owner.find_by_group).parameters
            assert "store_id" not in inspect.signature(owner.find_latest_group).parameters
            assert "store_id" not in inspect.signature(owner.find_last_feedback_adjusted_at).parameters
            assert "store_id" not in inspect.signature(owner.record).parameters

    def test_calling_positionally_is_a_runtime_error(self):
        """정적 타입체커가 없으므로 실제 강제력은 런타임 TypeError 다."""
        repo, _ = _repo()
        with pytest.raises(TypeError):
            repo.find_by_group(STORE_ID, GROUP_ID)

    def test_record_takes_entities_not_scalars(self):
        """남길 이력은 엔티티다 — 값 조립이 저장소로 새면 어휘 규칙이 채널마다 갈린다."""
        repo, factory = _repo([_row()])
        repo.record(changes=[_change()])
        assert factory.compiled[-1].params["kind_m0"] == ScheduleChangeKind.UPDATED.value
        assert factory.compiled[-1].params["cause_m0"] == ScheduleChangeCause.FEEDBACK.value


class TestRecordEmitsOneStatementForOneGroup:
    def test_a_group_is_a_single_insert(self):
        """행 셋이 문장 하나다 — 행마다 왕복하면 묶음이 반쯤 남는 창이 생긴다."""
        repo, factory = _repo([_row(), _row(row_id=SIBLING_ID, iso_weekday=2)])
        repo.record(
            changes=[
                _change(),
                _change(row_id=SIBLING_ID, iso_weekday=2),
            ]
        )
        assert len(factory.statements) == 1, f"문장이 하나가 아니다 — {factory.statements}"
        insert = factory.statements[0]
        assert insert.startswith("INSERT INTO zone_schedule_changes")
        # 두 행이 한 `VALUES` 에 실렸다 — 목록 길이만큼 바인딩 접미사가 는다.
        assert "%(id_m0)s" in insert and "%(id_m1)s" in insert
        assert "RETURNING" in insert, "저장된 행을 되읽지 않으면 응답이 앱이 지은 시각을 말한다"

    def test_the_insert_does_not_carry_created_at(self):
        """`created_at` 은 DB 시계다 — 한 묶음이 같은 시각을 갖는 성질이 여기서 난다.

        앱이 행마다 시각을 지어 넣으면 *"마지막 묶음"* 판정과 추적 목록의 정렬이 호출부의
        성실함에 매달리고, 어긋난 날의 증상은 예외가 아니라 엉뚱한 묶음이 물리는 것이다.
        """
        repo, factory = _repo([_row()])
        repo.record(changes=[_change()])
        insert = factory.statements[0]
        columns = insert.split("(", 1)[1].split(")", 1)[0]
        assert "created_at" not in columns, f"INSERT 가 앱 시계를 싣고 있다 — {columns}"

    def test_an_empty_group_emits_nothing_at_all(self):
        """바뀐 것이 없는 저장이 정상 경로다 — 그때 세션도 안 연다.

        `VALUES` 가 비어 있는 INSERT 는 SQL 로 성립하지 않는다. 창구가 *"남길 것이 있나"* 로
        분기하지 않아도 되게 이 슬롯이 그 뜻을 진다.
        """
        repo, factory = _repo()
        assert repo.record(changes=[]) == []
        assert factory.statements == []
        assert factory.opened == []

    def test_everything_writes_in_one_session(self):
        repo, factory = _repo([_row()])
        repo.record(changes=[_change()])
        assert len(factory.opened) == 1

    def test_the_returned_entities_are_rebuilt_from_the_stored_rows(self):
        """반환은 입력 목록이 아니라 `RETURNING` 행이다 — 그래야 시각이 DB 것이다."""
        repo, _ = _repo([_row()])
        [stored] = repo.record(changes=[_change()])
        assert isinstance(stored, ZoneScheduleChange)
        assert stored.id == ROW_ID
        assert stored.group_id == GROUP_ID
        assert stored.kind is ScheduleChangeKind.UPDATED
        assert stored.cause is ScheduleChangeCause.FEEDBACK
        assert stored.created_at == NOW


class TestTheGroupLookupIsBoundedByTheStore:
    def test_the_statement_carries_both_the_group_and_the_store_predicate(self):
        repo, factory = _repo([_row()])
        repo.find_by_group(store_id=STORE_ID, group_id=GROUP_ID)
        assert len(factory.statements) == 1
        statement = factory.statements[0]
        assert "zone_schedule_changes.group_id = " in statement
        assert "zone_schedule_changes.store_id = " in statement, (
            "경계 술어가 없으면 클라이언트가 준 묶음 id 하나로 남의 매장 이력을 되돌린다"
        )
        params = set(factory.compiled[0].params.values())
        assert STORE_ID in params and GROUP_ID in params

    def test_the_group_is_ordered_by_the_schedule_coordinate(self):
        """한 묶음은 같은 시각에 저장돼 시각으로 차례가 안 정해진다 — 좌표가 그 차례다.

        좌표가 두 벌이라 정렬은 **있는 쪽**을 센다(`coalesce(after, before)`). 어느 한 벌만
        보고 정렬하면 그 벌이 비는 갈래 — 생성 행은 `before_*`, 삭제 행은 `after_*` 가
        빈다 — 가 NULL 로 몰려, 묶음 안의 차례가 시간표 차례와 안 맞는다.
        """
        repo, factory = _repo([_row()])
        repo.find_by_group(store_id=STORE_ID, group_id=GROUP_ID)
        assert (
            "ORDER BY coalesce(zone_schedule_changes.after_iso_weekday,"
            " zone_schedule_changes.before_iso_weekday),"
            " coalesce(zone_schedule_changes.after_at, zone_schedule_changes.before_at)"
        ) in factory.statements[0]

    def test_absence_is_an_empty_list_not_an_exception(self):
        """부재를 값으로 말한다 — 번역은 창구가 진다(포트 docstring).

        **없는 묶음과 남의 매장 묶음이 같은 빈 목록이다.** 가르면 존재 여부가 매장 밖으로
        새고, 되돌리기 창구는 어느 쪽이든 같은 답을 낸다.
        """
        repo, _ = _repo()
        assert repo.find_by_group(store_id=STORE_ID, group_id=GROUP_ID) == []


class TestTheLatestGroupIsOneStatement:
    def test_it_does_not_take_two_round_trips(self):
        """묶음 id 를 먼저 읽고 다시 묻는 두 왕복이면 그 사이가 창이다."""
        repo, factory = _repo([_row()])
        repo.find_latest_group(zone_id=ZONE_ID)
        assert len(factory.statements) == 1, f"문장이 하나가 아니다 — {factory.statements}"

    def test_the_inner_pick_is_the_newest_row_of_that_zone(self):
        """안쪽이 `zone_id` 술어 + `created_at DESC` + `LIMIT 1` 이다 — 인덱스 앞머리 그대로."""
        repo, factory = _repo([_row()])
        repo.find_latest_group(zone_id=ZONE_ID)
        statement = factory.statements[0]
        assert "zone_schedule_changes.zone_id = " in statement
        assert "ORDER BY zone_schedule_changes.created_at DESC" in statement, (
            "방향이 뒤집히면 그 존의 **첫** 묶음을 되돌린다"
        )
        assert "LIMIT" in statement
        assert "zone_schedule_changes.id DESC" in statement, (
            "동점 키가 없으면 같은 시각에 저장된 두 묶음 중 어느 것이 마지막인지 호출마다 갈린다"
        )

    def test_the_outer_query_takes_the_whole_group(self):
        """묶음째다 — 마지막 **행**만 되돌리면 확장으로 함께 밀린 형제가 밀린 채 남는다."""
        repo, factory = _repo([_row(), _row(row_id=SIBLING_ID, iso_weekday=2)])
        found = repo.find_latest_group(zone_id=ZONE_ID)
        assert "zone_schedule_changes.group_id = (SELECT" in factory.statements[0]
        assert [change.id for change in found] == [ROW_ID, SIBLING_ID]

    def test_there_is_no_store_predicate_here(self):
        """경계가 없는 것이 결정이다 — 존 소유 확인은 창구가 진다(포트 docstring)."""
        repo, factory = _repo([_row()])
        repo.find_latest_group(zone_id=ZONE_ID)
        # 컬럼 목록에는 `store_id` 가 실린다(엔티티가 그 값을 든다) — 없어야 하는 것은
        # **술어** 쪽이다.
        assert "zone_schedule_changes.store_id = " not in factory.statements[0]

    def test_a_zone_without_history_is_an_empty_list(self):
        repo, _ = _repo()
        assert repo.find_latest_group(zone_id=ZONE_ID) == []

    def test_reads_open_exactly_one_session(self):
        repo, factory = _repo([_row()])
        repo.find_latest_group(zone_id=ZONE_ID)
        assert len(factory.opened) == 1


class TestTheFeedbackCooldownMaterialIsATimeNotAGroup:
    """쿨다운이 묻는 것은 묶음이 아니라 **시각 하나**다 — 슬롯도 그만큼만 연다."""

    def test_it_counts_only_the_feedback_causes(self):
        """어휘 다섯 중 둘(`FEEDBACK`·`FEEDBACK_EXPAND`)만 술어에 실린다.

        운영자·점주가 편집 창구로 고친 것과 이관이 깐 것은 사장님이 누른 적이 없어 기다릴
        근거가 없다(`ZoneScheduleFeedbackService` 모듈 docstring).
        """
        repo, factory = _repo([_row()])
        repo.find_last_feedback_adjusted_at(zone_id=ZONE_ID)
        # 확장 바인딩이라 값이 목록 하나로 실린다 — 문장 문자열에는 안 남는다.
        bound = factory.compiled[0].params
        counted = [value for key, value in bound.items() if key.startswith("cause")]
        assert counted == [[ScheduleChangeCause.FEEDBACK.value, ScheduleChangeCause.FEEDBACK_EXPAND.value]]

    def test_it_takes_the_newest_one_in_a_single_statement(self):
        repo, factory = _repo([_row()])
        repo.find_last_feedback_adjusted_at(zone_id=ZONE_ID)
        assert len(factory.statements) == 1, f"문장이 하나가 아니다 — {factory.statements}"
        statement = factory.statements[0]
        assert "zone_schedule_changes.zone_id = " in statement
        assert "ORDER BY zone_schedule_changes.created_at DESC" in statement, (
            "방향이 뒤집히면 그 존의 **첫** 조정으로 쿨다운을 잰다"
        )
        assert "LIMIT" in statement

    def test_it_does_not_hand_back_the_group(self):
        """묶음째 내면 부르는 쪽이 목록을 걸러 답하게 되고, 그 자리가 이 판에서 샜던 곳이다."""
        repo, _ = _repo([_row()])
        assert repo.find_last_feedback_adjusted_at(zone_id=ZONE_ID) == NOW

    def test_a_zone_without_feedback_history_is_none(self):
        repo, _ = _repo()
        assert repo.find_last_feedback_adjusted_at(zone_id=ZONE_ID) is None


class TestTheReadSlotsJoinTheSurroundingTransaction:
    """조회 슬롯 셋이 주변 경계에 **합류한다** — 이 어댑터가 여는 예외다.

    확장(`ExpandFeedbackUsecase`)이 `find_by_group` 으로 번지게 할 묶음을 읽고,
    `find_latest_group` 으로 *"아직 그 존의 마지막 묶음인가"* 를 되묻는다. 피드백 접수
    (`CreateFeedbackUsecase`)는 `find_last_feedback_adjusted_at` 으로 연타를 잰다. 그
    읽기들이 락 밖이면 락은 쓰기만 줄 세우고 판정은 낡은 채다.

    **경계 밖 호출자의 동작은 안 바뀐다** — 그때는 `read_tx()` 가 자기 세션을 연다.
    """

    def test_the_read_slots_borrow_the_ambient_session(self):
        repo, factory = _repo()
        with write_tx(factory):
            repo.find_by_group(store_id=STORE_ID, group_id=GROUP_ID)
            repo.find_latest_group(zone_id=ZONE_ID)
            repo.find_last_feedback_adjusted_at(zone_id=ZONE_ID)
        assert len(factory.opened) == 1, (
            "조회가 자기 세션을 열었다 — 확장의 판정과 쓰기가 두 트랜잭션으로 갈린다"
        )

    def test_the_read_slots_open_their_own_session_outside_a_boundary(self):
        repo, factory = _repo()
        repo.find_by_group(store_id=STORE_ID, group_id=GROUP_ID)
        repo.find_latest_group(zone_id=ZONE_ID)
        repo.find_last_feedback_adjusted_at(zone_id=ZONE_ID)
        assert len(factory.opened) == 3, "경계 밖인데 슬롯들이 세션을 나눠 썼다"
