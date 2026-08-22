"""존 시간표 슬롯의 **시그니처 자체**와 발행 SQL 을 계약으로 재는 래칫.

CI 에 정적 타입체커가 없다(dev 의존성 = pytest·pytest-asyncio·import-linter·ruff).
그래서 `store_id: UUID` 는 문서일 뿐이고, 계약을 실제로 지키는 것은 **키워드 전용 +
기본값 부재 → 런타임 TypeError** 와, 아래 `_RecordingSessionFactory` 가 읽어내는 **발행된
SQL** 이다.

거울: tests/unit/test_zone_repository_contract.py.
시간표에만 있는 항목이 넷이다.

- **다건 INSERT 가 이 레포의 첫 사례다.** 프로덕션 코드에 다건 `.values([...])` 선례가
  0건이었다(단건 upsert 는 셋, 다건은 `dev_seed.py` 뿐인데 그 파일이 스스로 제거 대상이라
  선례가 못 된다). 그래서 *"목록 하나 = INSERT 문장 하나"* 를 여기서 문자열로 못박는다 —
  행마다 왕복을 도는 구현으로 바뀌면 빨개진다.
- **경계가 조인으로만 걸린다.** `zone_schedules` 에는 `store_id` 컬럼이 없어서(D3) 매장
  술어가 `zones` 를 지나야 한다. 그 조인이 빠져도 SQL 은 유효하므로 문장을 봐야 보인다.
- **락이 DELETE 보다 먼저이고, 강도가 `FOR NO KEY UPDATE` 다.** 순서가 뒤집히면 경계 판정
  전에 남의 매장 존의 시간표가 지워지고, 강도가 `FOR UPDATE` 로 올라가면 같은 존의 자식 FK
  INSERT 가 커밋까지 막혀 피드백 경로가 데드락으로 접힌다 — 둘 다 시그니처로는 원리상 안
  보이는 자리다.
- **표준 CRUD 슬롯을 안 연다.** 단건 C/U/D 가 서면 부분 갱신과 전체 교체가 한 테이블에
  공존하게 되고, 그 순간 통짜 교체가 남의 부분 갱신을 지운다. 그 슬롯이 *생기면* 안 되고,
  그것을 아래에서 잰다(래칫이 뒤집힌 자리).
"""

import inspect
from datetime import time
from uuid import UUID

import pytest
from sqlalchemy.dialects import postgresql

from app.core.adapters.outbound.persistence.repositories.postgres_zone_schedule_repository import (
    PostgresZoneScheduleRepository,
)
from app.core.adapters.outbound.persistence.write_tx import write_tx
from app.core.domain.models.zone.schedule import ZoneSchedule
from app.core.ports.repositories.zone_schedule_repository import ZoneScheduleRepository


# **방언을 명시로 고른다.** SQLAlchemy 의 기본(제네릭) 컴파일러는 락 강도를 못 적어
# `with_for_update(key_share=True)` 를 그냥 `FOR UPDATE` 로 찍는다 — 그 위에서 재면
# 강도 회귀가 이 그물을 그대로 통과한다. 형제 파일
# (`tests/unit/test_zone_operation_mode_repository_contract.py`)과 같은 선택이다.
_DIALECT = postgresql.dialect()

STORE_ID = UUID("019700ff-0000-7000-8000-0000000000a1")
ZONE_ID = UUID("019700ff-0000-7000-8000-0000000000b1")
OTHER_ZONE_ID = UUID("019700ff-0000-7000-8000-0000000000b2")


class _Result:
    """행이 0인 결과 — 이 파일이 재는 것은 반환값이 아니라 발행된 SQL 이다."""

    rowcount = 0

    def mappings(self) -> "_Result":
        return self

    def one_or_none(self) -> None:
        return None

    def first(self) -> None:
        return None

    def all(self) -> list:
        return []


class _RecordingSession:
    """실행하지 않고 받아 적기만 하는 세션 — 문장 문자열과 컴파일 결과를 함께 남긴다."""

    def __init__(self, statements: list[str], compiled: list) -> None:
        self.statements = statements
        self.compiled = compiled

    def execute(self, statement, params=None) -> _Result:
        compiled = statement.compile(dialect=_DIALECT)
        self.statements.append(" ".join(str(compiled).split()))
        # 바인딩된 **값**은 문장 문자열에 안 남는다(`%(store_id_1)s`). 값이 술어에 실제로
        # 들어갔는지는 컴파일 결과로만 보인다.
        self.compiled.append(compiled)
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

    def __init__(self):
        self.statements: list[str] = []
        self.compiled: list = []
        self.opened: list[_RecordingSession] = []

    def __call__(self) -> _RecordingSession:
        session = _RecordingSession(self.statements, self.compiled)
        self.opened.append(session)
        return session


class _ZoneFoundSession(_RecordingSession):
    """존 락 SELECT 만 1행을 내는 세션 — 그 뒤 문장들을 볼 수 있게 한다.

    락이 0행이면 구현이 거기서 끝나는 것이 계약이라(그것도 아래에서 잰다), DELETE·INSERT
    를 함께 보려면 첫 결과가 행을 내야 한다. 실 DB 왕복은
    `tests/integration/test_postgres_zone_schedule_repository_db.py` 가 진다.
    """

    class _LockedResult(_Result):
        def one_or_none(self) -> dict:
            return {"id": ZONE_ID}

    def execute(self, statement, params=None):
        recorded = super().execute(statement, params)
        if len(self.statements) == 1:
            return self._LockedResult()
        return recorded


class _ZoneFoundSessionFactory(_RecordingSessionFactory):
    def __call__(self) -> _ZoneFoundSession:
        session = _ZoneFoundSession(self.statements, self.compiled)
        self.opened.append(session)
        return session


def _repo() -> tuple[PostgresZoneScheduleRepository, _RecordingSessionFactory]:
    factory = _RecordingSessionFactory()
    return PostgresZoneScheduleRepository(factory), factory


def _repo_with_zone() -> tuple[PostgresZoneScheduleRepository, _ZoneFoundSessionFactory]:
    factory = _ZoneFoundSessionFactory()
    return PostgresZoneScheduleRepository(factory), factory


def _schedule(iso_weekday: int, at: time, setpoint_c: int | None, *, zone_id: UUID = ZONE_ID):
    return ZoneSchedule(zone_id=zone_id, iso_weekday=iso_weekday, at=at, setpoint_c=setpoint_c)


_ALL_SLOTS = ["find_all", "replace_all"]


class TestSlotSetIsExactlyTheContract:
    """포트 슬롯 집합 == 어댑터 공개 메서드 집합(**등식**).

    등식이 없으면 어댑터에 편의 메서드가 공개로 하나 늘어도 아무도 안 잡고, 그 순간
    "포트가 계약의 전부"라는 성질이 조용히 깨진다.
    """

    def test_port_declares_exactly_the_slots_we_opened(self):
        slots = frozenset(getattr(ZoneScheduleRepository, "__protocol_attrs__"))
        assert slots == frozenset(_ALL_SLOTS)

    def test_adapter_public_methods_equal_the_port_slots(self):
        public = frozenset(
            name
            for name in dir(PostgresZoneScheduleRepository)
            if not name.startswith("_") and callable(getattr(PostgresZoneScheduleRepository, name, None))
        )
        assert public == frozenset(_ALL_SLOTS), (
            f"어댑터 공개 메서드가 포트 슬롯과 다르다 — 남는 것 {sorted(public - set(_ALL_SLOTS))}, "
            f"빠진 것 {sorted(set(_ALL_SLOTS) - public)}. 내부용은 `_` 접두로 둔다"
        )

    @pytest.mark.parametrize("slot", _ALL_SLOTS)
    def test_slot_is_defined_by_the_adapter_itself(self, slot):
        """Protocol 명시 상속의 함정 — 포트에서 이름을 바꾸고 어댑터에서 안 바꾸면
        **상속된 `...` 본문이 None 을 조용히 반환**하며 isinstance 검사도 통과한다."""
        assert slot in PostgresZoneScheduleRepository.__dict__, (
            f"`{slot}` 이 포트에서 상속만 되고 있다 — 호출하면 None 이 조용히 돌아온다"
        )

    def test_the_adapter_satisfies_the_port(self):
        repo, _ = _repo()
        assert isinstance(repo, ZoneScheduleRepository)

    def test_the_schedule_port_is_not_folded_into_the_zone_port(self):
        """두 포트가 갈려 있다는 것을 **이름 충돌 그 자체**로 잰다(D2).

        `find_all` 은 이미 양쪽에 다 있다 — 한쪽은 매장의 존 목록이고 한쪽은 존의 전환점
        목록이다. 한 포트에 담으면 그 둘이 같은 이름을 두고 부딪혀 슬롯화가 성립하지
        않는다(`ZoneRepository` docstring 이 적어 둔 함정). 그래서 재는 것은 "없음"이 아니라
        **같은 이름이 서로 다른 것을 뜻한다**는 사실이다.
        """
        from app.core.ports.repositories.zone_repository import ZoneRepository

        zone_find_all = [n for n in inspect.signature(ZoneRepository.find_all).parameters if n != "self"]
        schedule_find_all = [
            n for n in inspect.signature(ZoneScheduleRepository.find_all).parameters if n != "self"
        ]
        assert zone_find_all == ["store_id"]
        assert schedule_find_all == ["store_id", "zone_id"]
        assert zone_find_all != schedule_find_all, (
            "두 `find_all` 이 같은 인자를 받게 됐다 — 그러면 한 포트로 접히고, 그때 두 목록 중 "
            "하나는 이름을 잃는다"
        )
        # 전체 교체는 존 포트에 없다. 거기 서면 존 저장소가 남의 테이블을 쓰기 경로로 만진다.
        assert not hasattr(ZoneRepository, "replace_all")

    def test_there_are_no_single_row_crud_slots(self):
        """단건 C/U/D 를 안 연다 — 부분 갱신과 전체 교체가 공존하면 뒤엣것이 앞엣것을 지운다.

        전환점을 단건으로 다루는 호출자가 오늘 0이고(화면이 시간표 전체를 쥔다),
        점유자 없는 슬롯을 열면 다음 사람이 그것을 집어든다.
        """
        for name in ("create", "update", "delete", "find", "find_by", "upsert"):
            assert not hasattr(ZoneScheduleRepository, name), f"`{name}` 이 섰다 — 전체 교체 계약이 갈린다"
            assert not hasattr(PostgresZoneScheduleRepository, name)


class TestTheStoreBoundaryIsMandatoryAndComesFirst:
    """경계는 맨 앞·키워드 전용·기본값 없음 — 빼먹는 것이 문법적으로 불가능해야 한다."""

    @pytest.mark.parametrize("owner", [ZoneScheduleRepository, PostgresZoneScheduleRepository])
    @pytest.mark.parametrize("slot", _ALL_SLOTS)
    def test_scope_is_keyword_only_and_has_no_default(self, owner, slot):
        param = inspect.signature(getattr(owner, slot)).parameters["store_id"]
        assert param.kind is inspect.Parameter.KEYWORD_ONLY, f"{slot}: 위치인자로 두면 순서로 세게 된다"
        assert param.default is inspect.Parameter.empty, (
            f"{slot}: 경계에 기본값을 주면 경계를 빠뜨린 호출이 문법적으로 가능해진다 — fail-open"
        )

    @pytest.mark.parametrize("owner", [ZoneScheduleRepository, PostgresZoneScheduleRepository])
    @pytest.mark.parametrize("slot", _ALL_SLOTS)
    def test_the_boundary_is_the_first_argument(self, owner, slot):
        names = [n for n in inspect.signature(getattr(owner, slot)).parameters if n != "self"]
        assert names[0] == "store_id", f"{slot}: 경계가 맨 앞이 아니다 — {names}"

    @pytest.mark.parametrize("slot", _ALL_SLOTS)
    def test_the_boundary_has_no_any_store_arm(self, slot):
        """전역 조회를 안 연다 — 오늘 호출자가 0이고, 열려 있으면 그것으로 경계를 건너뛴다."""
        annotation = str(
            inspect.signature(getattr(ZoneScheduleRepository, slot)).parameters["store_id"].annotation
        )
        assert "AnyStore" not in annotation, f"{slot}: 경계에 전역 arm 이 생겼다 — 호출자를 먼저 대라"

    def test_calling_find_all_without_the_boundary_is_a_runtime_error(self):
        """정적 타입체커가 없으므로 실제 강제력은 런타임 TypeError 다."""
        repo, _ = _repo()
        with pytest.raises(TypeError):
            repo.find_all(zone_id=ZONE_ID)

    def test_replace_all_takes_entities_not_scalars(self):
        """저장 목록은 엔티티다 — 값 조립이 저장소로 새면 범위 규칙이 채널마다 갈린다."""
        for owner in (ZoneScheduleRepository, PostgresZoneScheduleRepository):
            names = [n for n in inspect.signature(owner.replace_all).parameters if n != "self"]
            assert names == ["store_id", "zone_id", "schedules"]


class TestAbsenceIsAValueNotAnException:
    """부재를 빈 목록으로 말하는 것이 이 포트의 계약이다 — **번역은 창구가 진다.**

    형제 포트(`ZoneRepository`)가 `None`/`False` 로 말하는 것과 같은 자리·같은 근거다
    (`get_zone_detail_usecase` 모듈 docstring). 다만 여기서는 대가가 더 날카롭다 —
    **빈 시간표와 존 부재가 둘 다 `[]`** 라, 그것을 가르는 존 존재 확인이 창구에 없으면
    남의 매장 존에 저장했다는 200 이 나간다(C3).
    """

    def test_find_all_returns_an_empty_list_when_there_is_nothing(self):
        repo, _ = _repo()
        assert repo.find_all(store_id=STORE_ID, zone_id=ZONE_ID) == []

    def test_replace_all_returns_an_empty_list_instead_of_raising(self):
        repo, factory = _repo()
        assert repo.replace_all(store_id=STORE_ID, zone_id=ZONE_ID, schedules=[]) == []
        # 락 SELECT 가 0행이라 DELETE 까지 안 간다.
        assert len(factory.statements) == 1


class TestEmittedStatementsMatchTheContract:
    """발행 SQL 이 계약대로인지 — 시그니처만으로는 안 보이는 자리들."""

    def test_find_all_reaches_the_store_boundary_through_zones(self):
        """이 테이블엔 `store_id` 가 없다(D3) — 경계는 `zones` 조인으로만 걸린다."""
        repo, factory = _repo()
        repo.find_all(store_id=STORE_ID, zone_id=ZONE_ID)
        statement = factory.statements[0]
        assert "JOIN zones" in statement, "조인이 없으면 남의 매장 존의 시간표가 딸려 나온다"
        assert "zones.store_id = " in statement
        assert "zone_schedules.zone_id = " in statement
        assert set(factory.compiled[0].params.values()) == {ZONE_ID, STORE_ID}

    def test_find_all_orders_by_the_coordinate(self):
        """정렬을 저장소가 진다 — 안 지면 화면과 도메인 판정의 순서가 갈린다."""
        repo, factory = _repo()
        repo.find_all(store_id=STORE_ID, zone_id=ZONE_ID)
        assert "ORDER BY zone_schedules.iso_weekday, zone_schedules.at" in factory.statements[0]

    def test_find_all_does_not_lock(self):
        """읽기 슬롯이라 켜면 그 존의 전환점을 전부 커밋까지 쥔다."""
        repo, factory = _repo()
        repo.find_all(store_id=STORE_ID, zone_id=ZONE_ID)
        assert "FOR UPDATE" not in factory.statements[0]

    def test_replace_all_locks_the_zone_before_it_deletes(self):
        """락이 DELETE 보다 먼저다 — 뒤집히면 경계 판정 전에 남의 시간표가 지워진다."""
        repo, factory = _repo()
        repo.replace_all(store_id=STORE_ID, zone_id=ZONE_ID, schedules=[])
        assert len(factory.statements) == 1, "락 SELECT 가 0행인데 뒤 문장이 나갔다"
        locking = factory.statements[0]
        assert locking.startswith("SELECT")
        assert "FOR " in locking, "잠그는 SELECT 가 아니다"
        assert "zones.store_id = " in locking, "경계 밖 존을 잠그면 남의 매장 행을 붙잡는다"
        assert "zone_schedules" not in locking, "락 순서가 zones → zone_schedules 가 아니다"

    def test_the_zone_lock_is_no_key_update_not_for_update(self):
        """강도가 `FOR NO KEY UPDATE` 다 — `FOR UPDATE` 로 올리면 두 가지가 함께 깨진다.

        `FOR UPDATE` 는 자식 FK INSERT 가 부모 행에 자동으로 잡는 `FOR KEY SHARE` 와
        충돌한다. 그래서 (a) 같은 존의 `comfort_feedback`·`aircons` INSERT 가 이 트랜잭션
        커밋까지 줄을 서고, (b) 그 INSERT 를 먼저 낸 트랜잭션이 같은 `UnitOfWork` 안에서
        이 락으로 올라오는 경로(`create_feedback_usecase`)가 KEY SHARE 승격끼리 맞물려
        `DeadlockDetected` → 무번역 500 이 된다.

        낮춰도 잃는 것이 없다는 것(존 삭제 차단·동시 교체 직렬화 유지)은 실 DB 그물이
        진다: `tests/integration/test_postgres_zone_schedule_repository_db.py`.
        """
        repo, factory = _repo()
        repo.replace_all(store_id=STORE_ID, zone_id=ZONE_ID, schedules=[])
        locking = factory.statements[0]
        assert "FOR NO KEY UPDATE" in locking, f"존 락 강도가 내려갔거나 올라갔다 — {locking}"
        # `FOR NO KEY UPDATE` 는 `FOR UPDATE` 를 부분문자열로 품지 않는다. 그래서 이 한 줄이
        # 강도 회귀(`with_for_update()`)를 그대로 잡는다.
        assert "FOR UPDATE" not in locking

    def test_replace_all_is_one_session(self):
        """삭제와 삽입이 **한 세션**이다 — 갈리면 그 사이에 시간표가 빈 채로 관측된다."""
        repo, factory = _repo_with_zone()
        repo.replace_all(
            store_id=STORE_ID,
            zone_id=ZONE_ID,
            schedules=[_schedule(1, time(7, 0), 23)],
        )
        assert len(factory.opened) == 1, "전체 교체가 세션을 둘 이상 열었다 — 원자성이 깨진다"

    def test_replace_all_deletes_then_inserts_in_one_statement_each(self):
        """목록 하나 = INSERT 문장 하나. 행마다 왕복을 돌면 여기서 빨개진다."""
        repo, factory = _repo_with_zone()
        repo.replace_all(
            store_id=STORE_ID,
            zone_id=ZONE_ID,
            schedules=[
                _schedule(1, time(7, 0), 23),
                _schedule(1, time(14, 30), None),
                _schedule(6, time(10, 0), 23),
            ],
        )
        assert len(factory.statements) == 3, f"문장이 셋이 아니다 — {factory.statements}"
        lock, removal, insertion = factory.statements
        assert lock.startswith("SELECT")
        assert removal.startswith("DELETE FROM zone_schedules")
        assert "zone_schedules.zone_id = " in removal
        assert insertion.startswith("INSERT INTO zone_schedules")
        assert "RETURNING" in insertion
        # 세 행이 한 `VALUES` 절에 들어간다 — 값 자리가 행마다 하나씩이다.
        assert insertion.count("(%(zone_id_m0)s") + insertion.count("(:zone_id_m0") == 1
        params = factory.compiled[2].params
        assert {"zone_id_m0", "zone_id_m1", "zone_id_m2"} <= set(params)

    def test_replace_all_deletes_the_whole_zone_not_a_weekday(self):
        """존 축 하나로 지운다 — 요일로 좁히면 통짜 교체 계약이 슬롯 안에서 갈린다."""
        repo, factory = _repo_with_zone()
        repo.replace_all(store_id=STORE_ID, zone_id=ZONE_ID, schedules=[_schedule(1, time(7, 0), 23)])
        removal = factory.statements[1]
        assert "iso_weekday" not in removal, "삭제가 요일로 좁혀졌다 — 그러면 전체 교체가 아니다"

    def test_replace_all_emits_no_insert_for_an_empty_list(self):
        """빈 목록은 "전부 지운다" 다 — `VALUES` 가 빈 INSERT 는 SQL 로 성립하지 않는다."""
        repo, factory = _repo_with_zone()
        assert repo.replace_all(store_id=STORE_ID, zone_id=ZONE_ID, schedules=[]) == []
        assert len(factory.statements) == 2
        assert factory.statements[1].startswith("DELETE FROM zone_schedules")

    def test_the_inserted_zone_axis_comes_from_the_argument_not_the_entity(self):
        """엔티티가 든 `zone_id` 를 쓰면 잠근 존 밖으로 행이 앉는다.

        경계 술어를 통과한 호출이 남의 존 시간표를 덮는 경로가 여기서 열린다 — 좌표의 존
        축과 경계가 같은 값에서 나와야 그 창이 없다.
        """
        repo, factory = _repo_with_zone()
        repo.replace_all(
            store_id=STORE_ID,
            zone_id=ZONE_ID,
            schedules=[_schedule(1, time(7, 0), 23, zone_id=OTHER_ZONE_ID)],
        )
        params = factory.compiled[2].params
        assert params["zone_id_m0"] == ZONE_ID, "엔티티의 zone_id 가 저장 좌표를 정했다 — 경계 밖 쓰기다"

    def test_replace_all_lets_the_database_stamp_updated_at(self):
        """`updated_at` 은 `server_default now()` 다 — 내려보낼 앱 시계가 엔티티에 없다."""
        repo, factory = _repo_with_zone()
        repo.replace_all(store_id=STORE_ID, zone_id=ZONE_ID, schedules=[_schedule(1, time(7, 0), 23)])
        insertion = factory.statements[2]
        assert "updated_at" not in insertion.split("RETURNING")[0], (
            "INSERT 가 `updated_at` 을 적었다 — 그 컬럼은 DB 시계 자리다"
        )


class TestTheReadSlotJoinsTheSurroundingTransaction:
    """`find_all` 이 주변 경계에 **합류한다** — 이 어댑터가 여는 예외다.

    되돌리기(`RevertScheduleChangeUsecase`)가 여기서 읽은 목록을 그대로 되짚어
    `replace_all` 로 되쓴다. 읽기와 쓰기가 다른 트랜잭션이면 교체가 잡는 존 락은 쓰기만 줄
    세우고, 줄 뒤에서 깨어난 되돌리기가 그 사이에 앉은 저장을 낡은 값으로 덮는다.

    **경계 밖 호출자의 동작은 안 바뀐다** — 그때는 `read_tx()` 가 자기 세션을 연다. 그
    사실도 아래에서 함께 잰다.
    """

    def test_find_all_borrows_the_ambient_session(self):
        repo, factory = _repo()
        with write_tx(factory):
            repo.find_all(store_id=STORE_ID, zone_id=ZONE_ID)
        assert len(factory.opened) == 1, (
            "조회가 자기 세션을 열었다 — 되돌리기의 판정과 쓰기가 두 트랜잭션으로 갈린다"
        )

    def test_find_all_opens_its_own_session_outside_a_boundary(self):
        repo, factory = _repo()
        repo.find_all(store_id=STORE_ID, zone_id=ZONE_ID)
        assert len(factory.opened) == 1, "경계 밖인데 세션을 안 열었다"
