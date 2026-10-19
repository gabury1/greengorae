"""존 운영 모드 슬롯의 **시그니처 자체**와 발행 SQL 을 계약으로 재는 래칫.

CI 에 정적 타입체커가 없다(dev 의존성 = pytest·pytest-asyncio·import-linter·ruff).
그래서 타입 힌트는 문서일 뿐이고, 계약을 실제로 지키는 것은 **키워드 전용 + 기본값 부재 →
런타임 TypeError** 와, 아래 `_RecordingSessionFactory` 가 읽어내는 **발행된 SQL** 이다.

거울: tests/unit/test_zone_schedule_repository_contract.py.
모드 축에만 있는 항목이 넷이다.

- **취소가 삽입과 한 트랜잭션이다.** 이 슬롯의 존재 이유가 그것이다 — 갈리면 지난 예약의
  `AUTO` 가 나중에 발동해 사장님의 존이 혼자 자동으로 돌아간다. 문장 순서와 세션 수를
  여기서 못박는다.
- **취소 대상은 *미래* 행뿐이다.** 이미 효력이 시작된 행을 함께 접으면 *"그때 사장님이 수동
  으로 돌렸다"* 는 이력이 사라진다 — 술어의 부등호 방향 하나가 그 갈림이라 문장을 봐야 한다.
- **시계가 DB 것이다.** 술어의 기준시각과 `cancelled_at` 스탬프가 같은 값이어야 그 사이에
  창이 없다. 시그니처에 `now` 가 없는 것이 그 설계의 표면이고, 문장 하나(`SELECT now()`)가
  그 구현이다.
- **매장 경계 인자가 없다.** 형제 포트(`ZoneScheduleRepository`)와 갈리는 자리라, 그것이
  실수가 아니라 결정임을 아래에서 명시로 잰다(근거는 포트 docstring).
"""

import inspect
from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest
from sqlalchemy.dialects import postgresql

from app.core.adapters.outbound.persistence.repositories.postgres_zone_operation_mode_repository import (
    PostgresZoneOperationModeRepository,
)
from app.core.domain.models.zone.enums.operation_mode import OperationMode
from app.core.domain.models.zone.operation_mode import ZoneOperationMode
from app.core.ports.repositories.zone_operation_mode_repository import ZoneOperationModeRepository


ZONE_ID = UUID("019702ff-0000-7000-8000-0000000000b1")
OTHER_ZONE_ID = UUID("019702ff-0000-7000-8000-0000000000b2")
ROW_ID = UUID("019702ff-0000-7000-8000-0000000000c1")
LIVE_ID = UUID("019702ff-0000-7000-8000-0000000000c2")
NOW = datetime(2026, 8, 21, 12, 0, tzinfo=timezone.utc)

# 대역 세션이 문장을 문자열로 남길 때 쓰는 방언. 기본(generic) 방언은 `DISTINCT ON` 도
# `RETURNING` 도 못 그려서, 재는 대상이 아니라 도구가 먼저 터진다.
_DIALECT = postgresql.dialect()


class _Result:
    """행이 0인 결과 — 이 파일이 재는 것은 반환값이 아니라 발행된 SQL 이다."""

    rowcount = 0

    def mappings(self) -> "_Result":
        return self

    def one_or_none(self) -> None:
        return None

    def all(self) -> list:
        return []

    def scalar_one(self) -> datetime:
        """`SELECT now()` 의 자리 — 대역에서도 tz-aware 를 준다.

        naive 를 주면 엔티티(`ZoneOperationMode.cancel`)가 그 자리에서 거절하므로, 이
        대역이 실제 컬럼(`timestamptz`)과 같은 모양을 유지해야 취소 경로가 돈다.
        """
        return NOW


class _RecordingSession:
    """실행하지 않고 받아 적기만 하는 세션 — 문장 문자열과 컴파일 결과를 함께 남긴다."""

    def __init__(self, statements: list[str], compiled: list) -> None:
        self.statements = statements
        self.compiled = compiled

    def execute(self, statement, params=None) -> _Result:
        compiled = statement.compile(dialect=_DIALECT)
        self.statements.append(" ".join(str(compiled).split()))
        # 바인딩된 **값**은 문장 문자열에 안 남는다(`%(zone_id_1)s`). 값이 술어에 실제로
        # 들어갔는지는 컴파일 결과로만 보인다.
        self.compiled.append(compiled)
        return self._result_for(len(self.statements))

    def _result_for(self, index: int) -> _Result:
        return _Result()

    def commit(self) -> None:
        pass

    def rollback(self) -> None:
        pass

    def __enter__(self) -> "_RecordingSession":
        return self

    def __exit__(self, *exc) -> bool:
        return False


class _RecordingSessionFactory:
    """발행되는 문장만 모으는 세션 팩토리 — 실 DB 없이 SQL 문자열을 본다."""

    session_class = _RecordingSession

    def __init__(self, live_rows: list[dict] | None = None):
        self.statements: list[str] = []
        self.compiled: list = []
        self.opened: list[_RecordingSession] = []
        self.live_rows = live_rows or []

    def __call__(self) -> _RecordingSession:
        session = self.session_class(self.statements, self.compiled)
        self.opened.append(session)
        return session


class _ZoneFoundSession(_RecordingSession):
    """존 락이 1행을 내는 세션 — 그 뒤 문장들을 볼 수 있게 한다.

    락이 0행이면 구현이 거기서 끝나는 것이 계약이라(그것도 아래에서 잰다), 취소·삽입을
    함께 보려면 첫 결과가 행을 내야 한다. 실 DB 왕복은
    `tests/integration/test_postgres_zone_operation_mode_repository_db.py` 가 진다.
    """

    live_rows: list[dict] = []

    class _LockedResult(_Result):
        def one_or_none(self) -> dict:
            return {"id": ZONE_ID}

    class _LiveResult(_Result):
        def __init__(self, rows: list[dict]) -> None:
            self.rows = rows

        def all(self) -> list[dict]:
            return self.rows

    def _result_for(self, index: int) -> _Result:
        if index == 1:
            return self._LockedResult()
        if index == 3:
            return self._LiveResult(self.live_rows)
        return _Result()


class _ZoneFoundSessionFactory(_RecordingSessionFactory):
    def __call__(self) -> _ZoneFoundSession:
        session = _ZoneFoundSession(self.statements, self.compiled)
        session.live_rows = self.live_rows
        self.opened.append(session)
        return session


def _repo() -> tuple[PostgresZoneOperationModeRepository, _RecordingSessionFactory]:
    factory = _RecordingSessionFactory()
    return PostgresZoneOperationModeRepository(factory), factory


def _repo_with_zone(
    live_rows: list[dict] | None = None,
) -> tuple[PostgresZoneOperationModeRepository, _ZoneFoundSessionFactory]:
    factory = _ZoneFoundSessionFactory(live_rows)
    return PostgresZoneOperationModeRepository(factory), factory


def _directive(
    mode: OperationMode,
    effective_at: datetime,
    *,
    row_id: UUID = ROW_ID,
    zone_id: UUID = ZONE_ID,
) -> ZoneOperationMode:
    return ZoneOperationMode(
        id=row_id,
        zone_id=zone_id,
        mode=mode,
        effective_at=effective_at,
        created_at=NOW,
    )


def _live_row(effective_at: datetime) -> dict:
    """저장소가 되읽는 *살아 있는 미래 행* 한 줄의 대역."""
    return {
        "id": LIVE_ID,
        "zone_id": ZONE_ID,
        "mode": OperationMode.AUTO.value,
        "effective_at": effective_at,
        "cancelled_at": None,
        "actor_member_id": None,
        "created_at": NOW,
    }


_ALL_SLOTS = ["find_effective", "find_effective_for_zones", "schedule"]


class TestSlotSetIsExactlyTheContract:
    """포트 슬롯 집합 == 어댑터 공개 메서드 집합(**등식**).

    등식이 없으면 어댑터에 편의 메서드가 공개로 하나 늘어도 아무도 안 잡고, 그 순간
    "포트가 계약의 전부"라는 성질이 조용히 깨진다.
    """

    def test_port_declares_exactly_the_slots_we_opened(self):
        slots = frozenset(getattr(ZoneOperationModeRepository, "__protocol_attrs__"))
        assert slots == frozenset(_ALL_SLOTS)

    def test_adapter_public_methods_equal_the_port_slots(self):
        public = frozenset(
            name
            for name in dir(PostgresZoneOperationModeRepository)
            if not name.startswith("_") and callable(getattr(PostgresZoneOperationModeRepository, name, None))
        )
        assert public == frozenset(_ALL_SLOTS), (
            f"어댑터 공개 메서드가 포트 슬롯과 다르다 — 남는 것 {sorted(public - set(_ALL_SLOTS))}, "
            f"빠진 것 {sorted(set(_ALL_SLOTS) - public)}. 내부용은 `_` 접두로 둔다"
        )

    @pytest.mark.parametrize("slot", _ALL_SLOTS)
    def test_slot_is_defined_by_the_adapter_itself(self, slot):
        """Protocol 명시 상속의 함정 — 포트에서 이름을 바꾸고 어댑터에서 안 바꾸면
        **상속된 `...` 본문이 None 을 조용히 반환**하며 isinstance 검사도 통과한다."""
        assert slot in PostgresZoneOperationModeRepository.__dict__, (
            f"`{slot}` 이 포트에서 상속만 되고 있다 — 호출하면 None 이 조용히 돌아온다"
        )

    def test_the_adapter_satisfies_the_port(self):
        repo, _ = _repo()
        assert isinstance(repo, ZoneOperationModeRepository)

    def test_there_is_no_standalone_cancel_slot(self):
        """단건 취소를 안 연다 — 취소는 *새 예약* 절차의 일부지 혼자 서는 동작이 아니다(D5).

        열어 두면 새 예약이 그 슬롯을 안 거치고 삽입만 하는 경로가 생기고, 그때 지난 예약의
        `AUTO` 가 나중에 발동한다. 점유자 없는 슬롯을 선언하지 않는다.
        """
        for name in ("cancel", "create", "update", "delete", "find", "find_all", "find_by", "upsert"):
            assert not hasattr(ZoneOperationModeRepository, name), (
                f"`{name}` 이 섰다 — 취소+삽입이 한 절차라는 계약이 갈린다"
            )
            assert not hasattr(PostgresZoneOperationModeRepository, name)


class TestTheArgumentsAreKeywordOnlyAndTheBoundaryLivesUpstream:
    """인자는 전부 키워드 전용이고, **매장 경계는 이 포트에 없다.**"""

    @pytest.mark.parametrize("owner", [ZoneOperationModeRepository, PostgresZoneOperationModeRepository])
    @pytest.mark.parametrize(
        "slot,names",
        [
            ("find_effective", ["zone_id", "now"]),
            ("find_effective_for_zones", ["zone_ids", "now"]),
            ("schedule", ["zone_id", "rows"]),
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

    @pytest.mark.parametrize("slot", _ALL_SLOTS)
    def test_there_is_no_store_boundary_argument(self, slot):
        """**경계가 없는 것이 결정이다** — 실수로 빠진 것이 아니다(포트 docstring).

        존 소유 확인을 창구가 지는 형태이고 선례는 `FeedbackRepository` 다:
        `CreateFeedbackUsecase` 가 `ZoneRepository.find(store_id=…)` 로 먼저 묻고 아니면
        `ZONE_NOT_IN_STORE` 로 접는다. 세션이 거기까지만 오기 때문이다.

        NOTE 이 테스트가 빨개졌다면 둘 중 하나다 — 경계를 여기로 옮겼거나(그러면 형제 포트처럼
        **맨 앞·키워드 전용**이어야 하고 어댑터가 `zones` 조인/술어를 실제로 걸어야 한다),
        아니면 창구가 지던 확인이 조용히 사라졌다.
        """
        for owner in (ZoneOperationModeRepository, PostgresZoneOperationModeRepository):
            assert "store_id" not in inspect.signature(getattr(owner, slot)).parameters

    def test_calling_schedule_positionally_is_a_runtime_error(self):
        """정적 타입체커가 없으므로 실제 강제력은 런타임 TypeError 다."""
        repo, _ = _repo()
        with pytest.raises(TypeError):
            repo.schedule(ZONE_ID, [])

    def test_schedule_takes_entities_not_scalars(self):
        """저장할 지시는 엔티티다 — 값 조립이 저장소로 새면 어휘·타임존 규칙이 채널마다 갈린다."""
        repo, factory = _repo_with_zone()
        repo.schedule(zone_id=ZONE_ID, rows=[_directive(OperationMode.MANUAL, NOW)])
        # 엔티티가 든 값이 그대로 문장에 실린다(어휘는 `OperationMode`, 시각은 aware).
        assert factory.compiled[-1].params["mode_m0"] == OperationMode.MANUAL.value


class TestAbsenceIsAValueNotAnException:
    """부재를 값으로 말하는 것이 이 포트의 계약이다 — **번역은 창구가 진다.**"""

    def test_find_effective_returns_none_when_there_is_no_directive(self):
        """행이 0개인 존은 `None` 이다 — 여기서 `AUTO` 행을 지어 돌려주지 않는다.

        지어 내면 누구도 누르지 않은 지시가 실체처럼 보이고, 그때 감사 축
        (`created_at`·`actor_member_id`)에 거짓말이 저장된다.
        """
        repo, _ = _repo()
        assert repo.find_effective(zone_id=ZONE_ID, now=NOW) is None

    def test_schedule_returns_an_empty_list_instead_of_raising(self):
        repo, factory = _repo()
        assert repo.schedule(zone_id=ZONE_ID, rows=[_directive(OperationMode.MANUAL, NOW)]) == []
        # 존 락이 0행이라 그 뒤 문장이 하나도 안 나간다 — 취소도 삽입도 없다.
        assert len(factory.statements) == 1


class TestEmittedStatementsMatchTheContract:
    """발행 SQL 이 계약대로인지 — 시그니처만으로는 안 보이는 자리들."""

    def test_find_effective_asks_for_the_latest_living_directive(self):
        """술어·정렬이 도메인 판정(`ZoneModeService.resolve_mode`)과 같은 것이라야 답이 같다."""
        repo, factory = _repo()
        repo.find_effective(zone_id=ZONE_ID, now=NOW)
        statement = factory.statements[0]
        assert statement.startswith("SELECT")
        assert "zone_operation_modes.cancelled_at IS NULL" in statement
        assert "zone_operation_modes.effective_at <= " in statement, (
            "부등호가 `<` 가 되면 예약 시각 정각에 도는 틱이 복귀를 한 틱 늦게 읽는다"
        )
        assert "ORDER BY zone_operation_modes.effective_at DESC" in statement
        assert "LIMIT" in statement
        assert set(factory.compiled[0].params.values()) >= {ZONE_ID, NOW}

    def test_find_effective_does_not_lock(self):
        """읽기 슬롯이라 락을 걸지 않는다 — 걸면 판정 한 번이 커밋까지 행을 쥔다."""
        repo, factory = _repo()
        repo.find_effective(zone_id=ZONE_ID, now=NOW)
        assert "FOR UPDATE" not in factory.statements[0]

    def test_schedule_locks_the_zone_before_anything_else(self):
        """락이 취소·삽입보다 먼저다 — 동시 예약 둘이 서로의 미래 행을 못 보는 것을 막는다."""
        repo, factory = _repo()
        repo.schedule(zone_id=ZONE_ID, rows=[])
        assert len(factory.statements) == 1, "락 SELECT 가 0행인데 뒤 문장이 나갔다"
        locking = factory.statements[0]
        assert locking.startswith("SELECT")
        assert "FOR " in locking, "잠그는 SELECT 가 아니다"
        assert "FROM zones" in locking
        assert "zone_operation_modes" not in locking, "락 순서가 zones → zone_operation_modes 가 아니다"

    def test_the_zone_lock_is_no_key_update_not_for_update(self):
        """강도가 `FOR NO KEY UPDATE` 다 — `FOR UPDATE` 로 올리면 두 가지가 함께 깨진다.

        `FOR UPDATE` 는 자식 FK INSERT 가 부모 행에 자동으로 잡는 `FOR KEY SHARE` 와
        충돌한다. 그래서 (a) 같은 존의 `comfort_feedback`·`aircons` INSERT 가 이 트랜잭션
        커밋까지 줄을 서고, (b) 그 INSERT 를 먼저 낸 트랜잭션이 나중에 이 락으로 올라오는
        경로에서 KEY SHARE 승격이 맞물려 `DeadlockDetected` → 무번역 500 이 된다.

        낮춰도 잃는 것이 없다는 것(존 삭제 차단·동시 예약 직렬화 유지)은 실 DB 그물이
        진다: `tests/integration/test_postgres_zone_schedule_repository_db.py`.
        """
        repo, factory = _repo()
        repo.schedule(zone_id=ZONE_ID, rows=[])
        locking = factory.statements[0]
        assert "FOR NO KEY UPDATE" in locking, f"존 락 강도가 내려갔거나 올라갔다 — {locking}"
        # `FOR NO KEY UPDATE` 는 `FOR UPDATE` 를 부분문자열로 품지 않는다. 그래서 이 한 줄이
        # 강도 회귀(`with_for_update()`)를 그대로 잡는다.
        assert "FOR UPDATE" not in locking

    def test_schedule_is_one_session(self):
        """취소와 삽입이 **한 세션**이다 — 갈리면 예약이 사라진 채로 관측된다."""
        repo, factory = _repo_with_zone([_live_row(NOW + timedelta(hours=8))])
        repo.schedule(zone_id=ZONE_ID, rows=[_directive(OperationMode.MANUAL, NOW)])
        assert len(factory.opened) == 1, "예약이 세션을 둘 이상 열었다 — 원자성이 깨진다"

    def test_schedule_reads_the_clock_from_the_database(self):
        """기준시각을 앱이 안 정한다 — 술어와 스탬프가 같은 값을 봐야 그 사이에 창이 없다.

        `schedule` 시그니처에 `now` 가 없는 것이 이 설계의 표면이고, 이 문장이 그 구현이다.
        """
        repo, factory = _repo_with_zone()
        repo.schedule(zone_id=ZONE_ID, rows=[])
        assert factory.statements[1] == "SELECT now() AS now_1"

    def test_schedule_cancels_only_living_future_rows(self):
        """접는 대상이 **미래** 행뿐이다 — 이미 효력이 시작된 행은 예약이 아니라 일어난 일이다.

        부등호가 뒤집히면 *"그때 사장님이 수동으로 돌렸다"* 는 이력이 새 예약 한 번에 접힌다.
        """
        repo, factory = _repo_with_zone()
        repo.schedule(zone_id=ZONE_ID, rows=[])
        selecting = factory.statements[2]
        assert selecting.startswith("SELECT")
        assert "zone_operation_modes.cancelled_at IS NULL" in selecting
        assert "zone_operation_modes.effective_at > " in selecting, (
            "부등호가 `>=` 나 `<` 가 되면 취소 대상이 이력까지 번진다"
        )

    def test_schedule_folds_the_reservations_in_one_statement(self):
        """살아 있는 미래 행이 있으면 UPDATE 하나로 접는다 — 행마다 왕복하지 않는다."""
        repo, factory = _repo_with_zone([_live_row(NOW + timedelta(hours=8))])
        repo.schedule(zone_id=ZONE_ID, rows=[_directive(OperationMode.MANUAL, NOW)])

        assert len(factory.statements) == 5, f"문장이 다섯이 아니다 — {factory.statements}"
        lock, clock, selecting, folding, insertion = factory.statements
        assert lock.startswith("SELECT")
        assert clock == "SELECT now() AS now_1"
        assert selecting.startswith("SELECT")
        assert folding.startswith("UPDATE zone_operation_modes SET cancelled_at=")
        assert "zone_operation_modes.id IN " in folding, (
            "취소 술어가 식별자 목록이 아니다 — 앞서 읽은 행 밖으로 번질 수 있다"
        )
        assert insertion.startswith("INSERT INTO zone_operation_modes")

    def test_schedule_emits_no_update_when_there_is_nothing_to_fold(self):
        """접을 것이 없으면 UPDATE 를 안 낸다 — 빈 술어의 UPDATE 는 그 존 전량을 겨눈다."""
        repo, factory = _repo_with_zone()
        repo.schedule(zone_id=ZONE_ID, rows=[_directive(OperationMode.MANUAL, NOW)])
        assert len(factory.statements) == 4, f"문장이 넷이 아니다 — {factory.statements}"
        assert not any(s.startswith("UPDATE") for s in factory.statements)

    def test_schedule_stamps_the_cancellation_with_the_clock_it_read(self):
        """`cancelled_at` 에 찍히는 값이 (2)에서 읽은 그 시각이다 — 두 시계가 안 섞인다."""
        repo, factory = _repo_with_zone([_live_row(NOW + timedelta(hours=8))])
        repo.schedule(zone_id=ZONE_ID, rows=[])
        folding = factory.compiled[3]
        assert folding.params["cancelled_at"] == NOW

    def test_schedule_inserts_the_whole_list_in_one_statement(self):
        """복귀 예약은 지금 행과 미래 행 **둘**이다 — 한 문장으로 나가야 사이가 없다."""
        repo, factory = _repo_with_zone()
        repo.schedule(
            zone_id=ZONE_ID,
            rows=[
                _directive(OperationMode.MANUAL, NOW),
                _directive(OperationMode.AUTO, NOW + timedelta(hours=8), row_id=LIVE_ID),
            ],
        )
        insertion = factory.statements[-1]
        assert insertion.startswith("INSERT INTO zone_operation_modes")
        assert "RETURNING" in insertion
        params = factory.compiled[-1].params
        assert {"zone_id_m0", "zone_id_m1"} <= set(params)

    def test_schedule_emits_no_insert_for_an_empty_list(self):
        """빈 목록은 "취소만 한다" 다 — `VALUES` 가 빈 INSERT 는 SQL 로 성립하지 않는다."""
        repo, factory = _repo_with_zone([_live_row(NOW + timedelta(hours=8))])
        assert repo.schedule(zone_id=ZONE_ID, rows=[]) == []
        assert not any(s.startswith("INSERT") for s in factory.statements)
        assert any(s.startswith("UPDATE") for s in factory.statements), "취소까지 같이 사라졌다"

    def test_the_inserted_zone_axis_comes_from_the_argument_not_the_entity(self):
        """엔티티가 든 `zone_id` 를 쓰면 잠근 존 밖으로 지시가 저장된다 — 한 호출이 두 존을 움직인다."""
        repo, factory = _repo_with_zone()
        repo.schedule(
            zone_id=ZONE_ID,
            rows=[_directive(OperationMode.MANUAL, NOW, zone_id=OTHER_ZONE_ID)],
        )
        assert factory.compiled[-1].params["zone_id_m0"] == ZONE_ID, (
            "엔티티의 zone_id 가 저장 좌표를 정했다 — 잠근 존 밖 쓰기다"
        )

    def test_schedule_lets_the_database_stamp_created_at(self):
        """`created_at` 은 `server_default now()` 다 — 취소 스탬프와 같은 트랜잭션 시계를 받는다."""
        repo, factory = _repo_with_zone()
        repo.schedule(zone_id=ZONE_ID, rows=[_directive(OperationMode.MANUAL, NOW)])
        insertion = factory.statements[-1]
        assert "created_at" not in insertion.split("RETURNING")[0], (
            "INSERT 가 `created_at` 을 적었다 — 그 컬럼은 DB 시계 자리이고, 앱 값을 쓰면 이 표의 "
            "시각이 두 시계로 갈린다"
        )
