"""존 시간표 슬롯의 **시그니처 자체**와 발행 SQL 을 계약으로 재는 래칫.

CI 에 정적 타입체커가 없다(dev 의존성 = pytest·pytest-asyncio·import-linter·ruff).
그래서 `store_id: UUID` 는 문서일 뿐이고, 계약을 실제로 지키는 것은 **키워드 전용 +
기본값 부재 → 런타임 TypeError** 와, 아래 `_RecordingSessionFactory` 가 읽어내는 **발행된
SQL** 이다.

거울: tests/unit/test_zone_operation_mode_repository_contract.py.
시간표에만 있는 항목이 다섯이다.

- **저장 단위가 전환점 하나다.** 통짜 교체(`replace_all`)가 사라졌고, 그 자리에 단건
  C/U/D 가 섰다. 그래서 이 파일이 재는 래칫이 뒤집혔다 — 예전에는 *"단건 슬롯이 서면 안
  된다"* 였고 지금은 *"통짜 교체가 다시 서면 안 된다"* 다(부분 갱신과 공존하는 순간
  뒤엣것이 앞엣것을 지운다).
- **경계가 조인으로만 걸린다.** `zone_schedules` 에는 `store_id` 컬럼이 없어서(D3) 매장
  술어가 `zones` 를 지나야 한다. 그 조인이 빠져도 SQL 은 유효하므로 문장을 봐야 보인다.
- **쓰기 셋이 존 락으로 시작하고, 강도가 `FOR NO KEY UPDATE` 다.** 순서가 뒤집히면 경계
  판정 전에 남의 매장 존의 행이 지워지고, 강도가 `FOR UPDATE` 로 올라가면 같은 존의 자식
  FK INSERT 가 커밋까지 막혀 피드백 경로가 데드락으로 접힌다 — 둘 다 시그니처로는 원리상
  안 보이는 자리다. 존이 없으면 **어떤 문장도 더 나가지 않는다**는 것도 여기서 잰다.
- **좌표 충돌은 `ValueError` 다.** `IntegrityError` 를 잡는 대신 존 락 안에서 미리 본다
  (터진 트랜잭션은 되살릴 수 없다). 선판정이 사라지면 문장 수로 티가 난다.
- **시각 편집이 UPDATE 다.** `at` 이 PK 안에 있어도 좌표 컬럼까지 SET 한다 — 지우고 다시
  세우면 같은 사건이 이력 두 줄이 되어 되돌리기가 한 번에 못 읽는다. SET 절에 좌표가
  들어갔는지는 문장을 봐야만 보인다.
"""

import inspect
from datetime import datetime, time, timezone
from uuid import UUID

import pytest
from pydantic import ValidationError
from sqlalchemy.dialects import postgresql

from app.core.adapters.outbound.persistence.repositories.postgres_zone_schedule_repository import (
    PostgresZoneScheduleRepository,
)
from app.core.adapters.outbound.persistence.write_tx import write_tx
from app.core.domain.models.zone.enums.rule_action import RuleAction
from app.core.domain.models.zone.enums.rule_comparison import RuleComparison
from app.core.domain.models.zone.enums.schedule_kind import ScheduleKind
from app.core.domain.models.zone.schedule import ZoneSchedule
from app.core.domain.models.zone.values.rule import RuleCondition, ZoneScheduleRule
from app.core.ports.repositories.zone_schedule_repository import ZoneScheduleRepository


# **방언을 명시로 고른다.** SQLAlchemy 의 기본(제네릭) 컴파일러는 락 강도를 못 적어
# `with_for_update(key_share=True)` 를 그냥 `FOR UPDATE` 로 찍는다 — 그 위에서 재면
# 강도 회귀가 이 그물을 그대로 통과한다. 형제 파일
# (`tests/unit/test_zone_operation_mode_repository_contract.py`)과 같은 선택이다.
_DIALECT = postgresql.dialect()

STORE_ID = UUID("019700ff-0000-7000-8000-0000000000a1")
ZONE_ID = UUID("019700ff-0000-7000-8000-0000000000b1")
OTHER_ZONE_ID = UUID("019700ff-0000-7000-8000-0000000000b2")

MONDAY = 1
SATURDAY = 6
AT = time(7, 0)
# 시각을 옮기는 편집의 목적지. 30분 격자에 없는 값이라 *"말한 값을 그대로"* 를 겸해 잰다.
MOVED_AT = time(6, 50)
STAMP = datetime(2026, 8, 24, 3, 0, tzinfo=timezone.utc)


def _row(
    iso_weekday: int, at: time, setpoint_c: int | None, *, zone_id: UUID = ZONE_ID, rule: dict | None = None
) -> dict:
    """저장소가 되읽는 한 행의 대역 — `updated_at` 까지 실제 컬럼 모양 그대로다.

    `kind` 는 안 주면 `setpoint_c`·`rule` 에서 고른다(S3) — `_insert` 류 헬퍼와 같은 관례.
    실물 저장소는 `row["kind"]` 를 그대로 읽으므로(계산이 아니다), 이 대역이 짝을 못 맞춘
    행을 내면 `ZoneSchedule` 생성자가 그 자리에서 거절한다.
    """
    kind = "RULE" if rule is not None else ("OFF" if setpoint_c is None else "SETPOINT")
    return {
        "zone_id": zone_id,
        "iso_weekday": iso_weekday,
        "at": at,
        "setpoint_c": setpoint_c,
        "kind": kind,
        "rule": rule,
        # 메모 칸이 없으면 행 대역이 실제 컬럼 모양과 갈리고, 복원이 대역 밑에서만 선다.
        "memo": None,
        "updated_at": STAMP,
    }


# `RETURNING` 이 내는 행의 기본 대역. **보낸 값과 일부러 다르다** — 슬롯이 인자를 그대로
# 되돌려주면(되읽지 않으면) 그 사실이 여기서 티가 난다.
_READ_BACK = _row(MONDAY, AT, 25)


class _Result:
    """행이 0인 결과 — 이 파일이 재는 것은 대체로 반환값이 아니라 발행된 SQL 이다."""

    rowcount = 0

    def mappings(self) -> "_Result":
        return self

    def one_or_none(self) -> None:
        return None

    def all(self) -> list:
        return []

    def one(self):
        raise AssertionError("행이 0인 결과에 `one()` 이 왔다 — 되읽기 문장이 계약 밖 순서로 나갔다")


class _RowResult(_Result):
    """행 하나를 내는 결과 — 락 SELECT 와 `RETURNING` 되읽기의 자리."""

    rowcount = 1

    def __init__(self, row: dict) -> None:
        self.row = row

    def one_or_none(self) -> dict:
        return self.row

    def one(self) -> dict:
        return self.row

    def all(self) -> list[dict]:
        return [self.row]


class _RecordingSession:
    """실행하지 않고 받아 적기만 하는 세션 — 문장 문자열과 컴파일 결과를 함께 남긴다.

    이 대역이 흉내 내는 DB 는 **존 락이 0행인 DB** 다. 그 뒤 문장까지 보려면
    `_ScriptedSession` 을 쓴다.
    """

    def __init__(self, statements: list[str], compiled: list) -> None:
        self.statements = statements
        self.compiled = compiled
        self.commits = 0

    def execute(self, statement, params=None) -> _Result:
        compiled = statement.compile(dialect=_DIALECT)
        self.statements.append(" ".join(str(compiled).split()))
        # 바인딩된 **값**은 문장 문자열에 안 남는다(`%(store_id_1)s`). 값이 술어에 실제로
        # 들어갔는지는 컴파일 결과로만 보인다.
        self.compiled.append(compiled)
        return self._result_for(self.statements[-1])

    def _result_for(self, sql: str) -> _Result:
        return _Result()

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        pass

    def __enter__(self) -> "_RecordingSession":
        return self

    def __exit__(self, *exc) -> bool:
        return False


class _ScriptedSession(_RecordingSession):
    """존이 있는 DB 의 대역 — 어떤 결과를 낼지 **문장 모양으로** 고른다.

    순서(몇 번째 문장)가 아니라 문장 자체로 가르는 이유는 `update` 다. 콜백이 좌표를
    옮겼는지에 따라 선판정 문장이 있기도 없기도 해서, 번호로 가르면 대역이 계약을 앞질러
    가정하게 된다. 실 DB 왕복은
    `tests/integration/test_postgres_zone_schedule_repository_db.py` 가 진다.
    """

    zone_found = True
    locked_row: dict | None = None
    taken = False
    read_back: dict = _READ_BACK
    deleted_row: dict | None = None

    def _result_for(self, sql: str) -> _Result:
        # (0) 존 락 — 경계 술어와 함께 걸린다.
        if sql.startswith("SELECT zones.id"):
            return _RowResult({"id": ZONE_ID}) if self.zone_found else _Result()
        # (1) 좌표 선판정(`_taken`) — 한 컬럼만 고르는 것이 이 문장의 표시다.
        if sql.startswith("SELECT zone_schedules.zone_id FROM"):
            return _RowResult(_row(MONDAY, AT, 30)) if self.taken else _Result()
        # (2) 대상 행 락 — 전 컬럼 + `FOR UPDATE`.
        if sql.startswith("SELECT zone_schedules.") and "FOR UPDATE" in sql:
            return _RowResult(self.locked_row) if self.locked_row is not None else _Result()
        if sql.startswith("DELETE"):
            # 지우는 문장도 `RETURNING` 으로 되읽는다 — 그 행이 이력의 `before_c` 다.
            return _RowResult(self.deleted_row) if self.deleted_row is not None else _Result()
        if "RETURNING" in sql:
            return _RowResult(self.read_back)
        return _Result()


class _RecordingSessionFactory:
    """발행되는 문장만 모으는 세션 팩토리 — 실 DB 없이 SQL 문자열을 본다."""

    session_class = _RecordingSession

    def __init__(self, **scripted) -> None:
        self.statements: list[str] = []
        self.compiled: list = []
        self.opened: list[_RecordingSession] = []
        self.scripted = scripted

    def __call__(self) -> _RecordingSession:
        session = self.session_class(self.statements, self.compiled)
        for name, value in self.scripted.items():
            setattr(session, name, value)
        self.opened.append(session)
        return session


class _ScriptedSessionFactory(_RecordingSessionFactory):
    session_class = _ScriptedSession


def _repo() -> tuple[PostgresZoneScheduleRepository, _RecordingSessionFactory]:
    """존이 **없는** DB — 쓰기 셋이 락에서 멈추는 것을 재는 자리."""
    factory = _RecordingSessionFactory()
    return PostgresZoneScheduleRepository(factory), factory


def _repo_with_zone(**scripted) -> tuple[PostgresZoneScheduleRepository, _ScriptedSessionFactory]:
    """존이 **있는** DB — 그 뒤 문장을 볼 수 있게 한다."""
    factory = _ScriptedSessionFactory(**scripted)
    return PostgresZoneScheduleRepository(factory), factory


def _schedule(iso_weekday: int, at: time, setpoint_c: int | None, *, zone_id: UUID = ZONE_ID):
    return ZoneSchedule.of_value(zone_id=zone_id, iso_weekday=iso_weekday, at=at, setpoint_c=setpoint_c)


def _with(schedule: ZoneSchedule, **changes) -> ZoneSchedule:
    """테스트 전용 새 인스턴스 헬퍼 — `mutate` 콜백이 이제 이 모양으로 값을 갈아 끼운다(S3).

    `ZoneSchedule` 이 `frozen=True` 라(그 모듈 docstring) 이 파일의 옛 `setattr(s, ...)`
    콜백들을 전부 이 헬퍼로 바꾼다. `kind` 를 명시로 안 주면 바뀐 `setpoint_c`·`rule` 에서
    다시 고른다(`ZoneSchedule.of_value` 와 같은 규칙) — 그래야 *"설정 온도만 바꿨는데 kind
    가 안 따라온다"* 류 실수를 이 헬퍼 하나가 막는다.
    """
    merged = schedule.model_dump()
    merged.update(changes)
    if "kind" not in changes and ("setpoint_c" in changes or "rule" in changes):
        if merged.get("rule") is not None:
            merged["kind"] = ScheduleKind.RULE
        elif merged.get("setpoint_c") is not None:
            merged["kind"] = ScheduleKind.SETPOINT
        else:
            merged["kind"] = ScheduleKind.OFF
    return ZoneSchedule(**merged)


def _call_create(repo: PostgresZoneScheduleRepository):
    return repo.create(store_id=STORE_ID, zone_id=ZONE_ID, schedule=_schedule(MONDAY, AT, 23))


def _call_update(repo: PostgresZoneScheduleRepository):
    return repo.update(store_id=STORE_ID, zone_id=ZONE_ID, iso_weekday=MONDAY, at=AT, mutate=lambda s: s)


def _call_delete(repo: PostgresZoneScheduleRepository):
    return repo.delete(store_id=STORE_ID, zone_id=ZONE_ID, iso_weekday=MONDAY, at=AT)


_ALL_SLOTS = ["find_all", "create", "update", "delete"]

# 매장 묶음 읽기. 경계가 매장 하나(`store_id`)가 아니라 여럿(`store_ids`)이라 위 넷과 따로 잰다.
_BATCH_SLOTS = ["find_on_weekday_for_stores"]

# 쓰기 셋. 셋이 같은 첫 단계(존 락)을 공유한다는 것이 이 목록의 뜻이다.
_WRITE_SLOTS = [("create", _call_create), ("update", _call_update), ("delete", _call_delete)]


class TestSlotSetIsExactlyTheContract:
    """포트 슬롯 집합 == 어댑터 공개 메서드 집합(**등식**).

    등식이 없으면 어댑터에 편의 메서드가 공개로 하나 늘어도 아무도 안 잡고, 그 순간
    "포트가 계약의 전부"라는 성질이 조용히 깨진다.
    """

    def test_port_declares_exactly_the_slots_we_opened(self):
        slots = frozenset(getattr(ZoneScheduleRepository, "__protocol_attrs__"))
        assert slots == frozenset(_ALL_SLOTS + _BATCH_SLOTS)

    def test_adapter_public_methods_equal_the_port_slots(self):
        public = frozenset(
            name
            for name in dir(PostgresZoneScheduleRepository)
            if not name.startswith("_") and callable(getattr(PostgresZoneScheduleRepository, name, None))
        )
        slots = set(_ALL_SLOTS + _BATCH_SLOTS)
        assert public == frozenset(slots), (
            f"어댑터 공개 메서드가 포트 슬롯과 다르다 — 남는 것 {sorted(public - slots)}, "
            f"빠진 것 {sorted(slots - public)}. 내부용은 `_` 접두로 둔다"
        )

    @pytest.mark.parametrize("slot", _ALL_SLOTS + _BATCH_SLOTS)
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

        저장 단위가 행으로 내려오면서 충돌이 더 넓어졌다 — 이제 `find_all`·`create`·
        `update`·`delete` 넷이 모두 양쪽에 있고, 한쪽은 매장의 존이고 한쪽은 존의
        전환점이다. 한 포트에 담으면 그 넷이 같은 이름을 두고 부딪혀 슬롯화가 성립하지
        않는다(`ZoneRepository` docstring 이 적어 둔 함정). 그래서 재는 것은 "없음"이 아니라
        **같은 이름이 서로 다른 것을 뜻한다**는 사실이다.
        """
        from app.core.ports.repositories.zone_repository import ZoneRepository

        def names(owner, slot):
            return [n for n in inspect.signature(getattr(owner, slot)).parameters if n != "self"]

        assert set(_ALL_SLOTS) <= set(dir(ZoneRepository)), (
            "네 이름이 양쪽에 다 있다는 것이 이 테스트의 전제다 — 전제가 깨지면 근거를 다시 써라"
        )
        assert names(ZoneRepository, "find_all") == ["store_id"]
        assert names(ZoneScheduleRepository, "find_all") == ["store_id", "zone_id"]
        assert names(ZoneRepository, "update") == ["store_id", "zone_id", "mutate"]
        assert names(ZoneScheduleRepository, "update") == [
            "store_id",
            "zone_id",
            "iso_weekday",
            "at",
            "mutate",
        ]
        for slot in _ALL_SLOTS:
            assert names(ZoneRepository, slot) != names(ZoneScheduleRepository, slot), (
                f"두 `{slot}` 이 같은 인자를 받게 됐다 — 그러면 한 포트로 접히고, 그때 둘 중 하나는 "
                "이름을 잃는다"
            )

    def test_there_is_no_whole_zone_replacement_slot(self):
        """통짜 교체를 안 연다 — 부분 갱신과 전체 교체가 공존하면 뒤엣것이 앞엣것을 지운다.

        **이 래칫은 뒤집힌 자리다.** 예전에는 여기서 단건 C/U/D 가 서는 것을 막았는데,
        호출자 넷 중 셋이 한 점만 건드린다는 사실이 드러나면서 저장 단위가 행으로
        내려왔다(포트 docstring). 지금 점유자가 없는 쪽은 통짜 교체이고, 그것이 다시 서면
        정수 하나를 바꾸는 편집이 존 전량을 읽고·다시 세우고·다시 쓰는 경로로 돌아간다.
        """
        for name in ("replace_all", "save_all", "upsert_all", "bulk_replace"):
            assert not hasattr(ZoneScheduleRepository, name), f"`{name}` 이 섰다 — 행 단위 계약이 갈린다"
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

    @pytest.mark.parametrize("owner", [ZoneScheduleRepository, PostgresZoneScheduleRepository])
    @pytest.mark.parametrize("slot", _ALL_SLOTS)
    def test_every_argument_is_keyword_only(self, owner, slot):
        """좌표가 셋이라(존·요일·시각) 위치인자면 순서 하나가 어긋나도 문법이 통과한다."""
        for name, param in inspect.signature(getattr(owner, slot)).parameters.items():
            if name == "self":
                continue
            assert param.kind is inspect.Parameter.KEYWORD_ONLY, f"{slot}.{name}: 위치인자다"

    @pytest.mark.parametrize("slot", _ALL_SLOTS)
    def test_the_boundary_has_no_any_store_arm(self, slot):
        """전역 조회를 안 연다 — 오늘 호출자가 0이고, 열려 있으면 그것으로 경계를 건너뛴다."""
        annotation = str(
            inspect.signature(getattr(ZoneScheduleRepository, slot)).parameters["store_id"].annotation
        )
        assert "AnyStore" not in annotation, f"{slot}: 경계에 전역 arm 이 생겼다 — 호출자를 먼저 대라"

    @pytest.mark.parametrize("owner", [ZoneScheduleRepository, PostgresZoneScheduleRepository])
    @pytest.mark.parametrize("slot", _BATCH_SLOTS)
    def test_batch_boundary_is_keyword_only_first_and_has_no_default(self, owner, slot):
        parameters = [p for n, p in inspect.signature(getattr(owner, slot)).parameters.items() if n != "self"]
        assert parameters[0].name == "store_ids", f"{slot}: 경계가 맨 앞이 아니다"
        assert all(p.kind is inspect.Parameter.KEYWORD_ONLY for p in parameters), f"{slot}: 위치인자가 있다"
        assert parameters[0].default is inspect.Parameter.empty, f"{slot}: 경계에 기본값이 있다 — fail-open"

    def test_calling_find_all_without_the_boundary_is_a_runtime_error(self):
        """정적 타입체커가 없으므로 실제 강제력은 런타임 TypeError 다."""
        repo, _ = _repo()
        with pytest.raises(TypeError):
            repo.find_all(zone_id=ZONE_ID)

    def test_create_takes_an_entity_not_scalars(self):
        """세울 전환점은 엔티티다 — 값 조립이 저장소로 새면 범위 규칙이 채널마다 갈린다.

        `mutate` 는 값 조립이 아니라 **존 락 뒤에 서는 자리**다(`update` 와 같은 모양) —
        세울 값이 락 안에서 읽은 시간표에 달린 호출자가 그것을 거기서 정한다.
        """
        for owner in (ZoneScheduleRepository, PostgresZoneScheduleRepository):
            names = [n for n in inspect.signature(owner.create).parameters if n != "self"]
            assert names == ["store_id", "zone_id", "schedule", "mutate"]

    def test_update_takes_a_callback_not_a_value(self):
        """고칠 값이 아니라 **콜백**을 받는다 — 무엇이 옳은지는 엔티티가 판정하기 때문이다.

        값을 받으면 저장소가 어느 필드를 고칠지 알아야 하고, 그 판정의 사본이 SET 절에
        생긴다(형제 포트 `ZoneRepository.update` 와 같은 모양·같은 근거).
        """
        for owner in (ZoneScheduleRepository, PostgresZoneScheduleRepository):
            names = [n for n in inspect.signature(owner.update).parameters if n != "self"]
            assert names == ["store_id", "zone_id", "iso_weekday", "at", "mutate"]

    def test_update_and_delete_take_the_whole_coordinate(self):
        """좌표는 셋이다 — 요일이나 시각이 빠지면 한 호출이 여러 전환점을 겨눈다."""
        for owner in (ZoneScheduleRepository, PostgresZoneScheduleRepository):
            names = [n for n in inspect.signature(owner.delete).parameters if n != "self"]
            assert names == ["store_id", "zone_id", "iso_weekday", "at"]


class TestAbsenceIsAValueNotAnException:
    """부재를 값으로 말하는 것이 이 포트의 계약이다 — **번역은 창구가 진다.**

    형제 포트(`ZoneRepository`)가 `None`/`False` 로 말하는 것과 같은 자리·같은 근거다
    (`get_zone_detail_usecase` 모듈 docstring). 다만 `find_all` 의 대가가 더 날카롭다 —
    **빈 시간표와 존 부재가 둘 다 `[]`** 라, 그것을 가르는 존 존재 확인이 창구에 없으면
    남의 매장 존에 저장했다는 200 이 나간다(C3).
    """

    def test_find_all_returns_an_empty_list_when_there_is_nothing(self):
        repo, _ = _repo()
        assert repo.find_all(store_id=STORE_ID, zone_id=ZONE_ID) == []

    def test_create_returns_none_when_the_zone_is_absent(self):
        repo, factory = _repo()
        assert _call_create(repo) is None

    def test_update_returns_none_when_the_zone_is_absent(self):
        repo, _ = _repo()
        assert _call_update(repo) is None

    def test_delete_returns_none_when_the_zone_is_absent(self):
        repo, _ = _repo()
        assert _call_delete(repo) is None

    def test_update_returns_none_when_the_coordinate_is_absent(self):
        """존은 있는데 그 좌표가 없다 — 부재는 부재이고, 여기서 세우지 않는다."""
        seen: list[ZoneSchedule] = []
        repo, factory = _repo_with_zone(locked_row=None)
        result = repo.update(
            store_id=STORE_ID,
            zone_id=ZONE_ID,
            iso_weekday=MONDAY,
            at=AT,
            mutate=lambda s: seen.append(s) or s,
        )
        assert result is None
        assert seen == [], "없는 행을 두고 콜백이 불렸다 — 무엇을 먹였다는 말인가"
        assert len(factory.statements) == 2, f"락 둘 뒤에 문장이 더 나갔다 — {factory.statements}"
        assert not any(s.startswith("UPDATE") for s in factory.statements)

    def test_delete_returns_none_when_nothing_was_removed(self):
        """존은 있는데 그 좌표가 없다 — `None` 이다. 존 부재와 안 가른다(부재는 부재다)."""
        repo, _ = _repo_with_zone(deleted_row=None)
        assert _call_delete(repo) is None

    def test_delete_returns_the_removed_switch(self):
        """지운 값을 이 슬롯이 낸다 — 그 값이 이력의 `before_c` 이고, 밖에서 미리 읽으면
        그 읽기가 존 락 앞이라 지운 값과 갈릴 수 있다."""
        repo, _ = _repo_with_zone(deleted_row=_row(MONDAY, AT, 23))
        assert _call_delete(repo) == _schedule(MONDAY, AT, 23)


class TestEveryWriteStartsWithTheZoneLock:
    """쓰기 셋(`create`·`update`·`delete`)이 **같은 첫 단계**을 공유한다.

    락 순서 `zones → zone_schedules` 를 그 이 단계가 진다. 셋 중 하나만 새치기해도 그
    경로에서 존 삭제와 데드락이 나고, 락보다 먼저 나간 문장은 경계 판정 밖이라 남의 매장
    존의 행을 만진 뒤에야 거절한다.
    """

    @pytest.mark.parametrize("slot,call", _WRITE_SLOTS, ids=[n for n, _ in _WRITE_SLOTS])
    def test_the_zone_lock_comes_before_any_other_statement(self, slot, call):
        repo, factory = _repo()
        call(repo)
        assert len(factory.statements) == 1, f"{slot}: 락 SELECT 가 0행인데 뒤 문장이 나갔다"
        locking = factory.statements[0]
        assert locking.startswith("SELECT")
        assert "FROM zones" in locking
        assert "FOR " in locking, "잠그는 SELECT 가 아니다"
        assert "zones.store_id = " in locking, "경계 밖 존을 잠그면 남의 매장 행을 붙잡는다"
        assert "zone_schedules" not in locking, "락 순서가 zones → zone_schedules 가 아니다"
        assert set(factory.compiled[0].params.values()) == {ZONE_ID, STORE_ID}

    @pytest.mark.parametrize("slot,call", _WRITE_SLOTS, ids=[n for n, _ in _WRITE_SLOTS])
    def test_the_zone_lock_is_no_key_update_not_for_update(self, slot, call):
        """강도가 `FOR NO KEY UPDATE` 다 — `FOR UPDATE` 로 올리면 두 가지가 함께 깨진다.

        `FOR UPDATE` 는 자식 FK INSERT 가 부모 행에 자동으로 잡는 `FOR KEY SHARE` 와
        충돌한다. 그래서 (a) 같은 존의 `comfort_feedback`·`aircons` INSERT 가 이 트랜잭션
        커밋까지 줄을 서고, (b) 그 INSERT 를 먼저 낸 트랜잭션이 같은 `UnitOfWork` 안에서
        이 락으로 올라오는 경로(`create_feedback_usecase`)가 KEY SHARE 승격끼리 맞물려
        `DeadlockDetected` → 무번역 500 이 된다.

        낮춰도 잃는 것이 없다는 것(존 삭제 차단·동시 편집 직렬화 유지)은 실 DB 그물이
        진다: `tests/integration/test_postgres_zone_schedule_repository_db.py`.
        """
        repo, factory = _repo()
        call(repo)
        locking = factory.statements[0]
        assert "FOR NO KEY UPDATE" in locking, f"{slot}: 존 락 강도가 내려갔거나 올라갔다 — {locking}"
        # `FOR NO KEY UPDATE` 는 `FOR UPDATE` 를 부분문자열로 품지 않는다. 그래서 이 한 줄이
        # 강도 회귀(`with_for_update()`)를 그대로 잡는다.
        assert "FOR UPDATE" not in locking

    @pytest.mark.parametrize("slot,call", _WRITE_SLOTS, ids=[n for n, _ in _WRITE_SLOTS])
    def test_each_write_is_one_session(self, slot, call):
        """락과 자기 문장이 **한 세션**이다 — 갈리면 락이 자기 쓰기를 안 지킨다."""
        repo, factory = _repo_with_zone(locked_row=_row(MONDAY, AT, 23), deleted_row=_row(MONDAY, AT, 23))
        call(repo)
        assert len(factory.opened) == 1, f"{slot}: 세션을 둘 이상 열었다 — 원자성이 깨진다"

    @pytest.mark.parametrize("slot,call", _WRITE_SLOTS, ids=[n for n, _ in _WRITE_SLOTS])
    def test_each_write_commits(self, slot, call):
        """쓰기 셋은 `write_tx()` 로 연다 — 그 헬퍼를 안 쓰면 쓴 값이 조용히 사라진다.

        어느 헬퍼를 쓰는지가 곧 그 메서드의 읽기/쓰기 구분이라(어댑터 클래스 docstring),
        커밋 여부가 그 구분의 관측 가능한 표면이다.
        """
        repo, factory = _repo_with_zone(locked_row=_row(MONDAY, AT, 23), deleted_row=_row(MONDAY, AT, 23))
        call(repo)
        assert factory.opened[0].commits == 1, f"{slot}: 커밋이 없다 — `write_tx()` 밖에서 썼다"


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

    def test_find_all_does_not_narrow_by_weekday(self):
        """선택 필터를 안 연다 — 열면 *"앞선 마지막 전환점"* 판정이 저장소와 도메인 둘로 갈린다."""
        repo, factory = _repo()
        repo.find_all(store_id=STORE_ID, zone_id=ZONE_ID)
        assert "iso_weekday = " not in factory.statements[0]

    def test_create_probes_the_coordinate_then_inserts_one_row(self):
        """세 문장이다 — 존 락 · 좌표 선판정 · 되읽는 INSERT."""
        repo, factory = _repo_with_zone()
        _call_create(repo)
        assert len(factory.statements) == 3, f"문장이 셋이 아니다 — {factory.statements}"
        lock, probe, insertion = factory.statements
        assert lock.startswith("SELECT zones.id")
        assert probe.startswith("SELECT zone_schedules.zone_id FROM zone_schedules")
        assert insertion.startswith("INSERT INTO zone_schedules")
        assert "RETURNING" in insertion, "되읽지 않으면 반환값이 보낸 값의 사본이 된다"
        params = factory.compiled[2].params
        assert params["iso_weekday"] == MONDAY
        assert params["at"] == AT
        assert params["setpoint_c"] == 23
        # `kind` 는 엔티티가 든 값을 그대로 싣는다 — 손으로 다시 안 잰다. 빠지면
        # NOT NULL 칼럼이라 INSERT 자체가 IntegrityError 로 터진다.
        assert params["kind"] == "SETPOINT"
        assert params["rule"] is None

    def test_the_inserted_zone_axis_comes_from_the_argument_not_the_entity(self):
        """엔티티가 든 `zone_id` 를 쓰면 잠근 존 밖으로 행이 저장된다.

        경계 술어를 통과한 호출이 남의 존 시간표를 덮는 경로가 여기서 열린다 — 좌표의 존
        축과 경계가 같은 값에서 나와야 그 창이 없다.
        """
        repo, factory = _repo_with_zone()
        repo.create(
            store_id=STORE_ID,
            zone_id=ZONE_ID,
            schedule=_schedule(MONDAY, AT, 23, zone_id=OTHER_ZONE_ID),
        )
        assert factory.compiled[2].params["zone_id"] == ZONE_ID, (
            "엔티티의 zone_id 가 저장 좌표를 정했다 — 경계 밖 쓰기다"
        )

    def test_create_lets_the_database_stamp_updated_at(self):
        """`updated_at` 은 `server_default now()` 다 — 내려보낼 앱 시계가 엔티티에 없다."""
        repo, factory = _repo_with_zone()
        _call_create(repo)
        insertion = factory.statements[2]
        assert "updated_at" not in insertion.split("RETURNING")[0], (
            "INSERT 가 `updated_at` 을 적었다 — 그 컬럼은 DB 시계 자리다"
        )

    def test_create_returns_what_the_database_read_back(self):
        """반환은 **저장소가 되읽어 준 것**이다 — 보낸 엔티티의 사본이 아니다."""
        repo, _ = _repo_with_zone(read_back=_row(MONDAY, AT, 25))
        created = repo.create(store_id=STORE_ID, zone_id=ZONE_ID, schedule=_schedule(MONDAY, AT, 23))
        assert created == _schedule(MONDAY, AT, 25)

    def test_update_locks_the_row_after_the_zone_and_without_the_join(self):
        """(1)단계 — 대상 행 락. 경계는 존 락에서 이미 걸렸으므로 여기선 좌표만 본다."""
        repo, factory = _repo_with_zone(locked_row=_row(MONDAY, AT, 23))
        _call_update(repo)
        row_lock = factory.statements[1]
        assert row_lock.startswith("SELECT zone_schedules.")
        assert "FOR UPDATE" in row_lock, "잠그지 않고 읽으면 판정과 쓰기 사이에 창이 생긴다"
        assert "JOIN zones" not in row_lock
        assert set(factory.compiled[1].params.values()) == {ZONE_ID, MONDAY, AT}

    def test_update_sets_the_coordinate_columns_too(self):
        """시각 편집이 UPDATE 다 — 좌표 컬럼이 SET 절에 없으면 이 슬롯으로 시각을 못 옮긴다.

        못 옮기면 창구는 `delete` + `create` 로 우회하고, 그 순간 같은 사건이 이력 두 줄이
        되어 되돌리기가 한 번에 못 읽는다(포트 docstring).
        """
        repo, factory = _repo_with_zone(locked_row=_row(MONDAY, AT, 23))
        repo.update(
            store_id=STORE_ID,
            zone_id=ZONE_ID,
            iso_weekday=MONDAY,
            at=AT,
            mutate=lambda s: _with(s, at=MOVED_AT),
        )
        updating = factory.statements[-1]
        assignment = updating.split(" WHERE ")[0]
        assert assignment.startswith("UPDATE zone_schedules SET")
        for column in ("iso_weekday=", "at=", "setpoint_c=", "kind=", "rule="):
            assert column in assignment, f"SET 절에 `{column}` 이 없다 — {assignment}"
        params = factory.compiled[-1].params
        # SET 은 콜백이 옮긴 새 좌표, WHERE 는 잠근 옛 좌표다.
        assert (params["iso_weekday"], params["at"]) == (MONDAY, MOVED_AT)
        assert (params["iso_weekday_1"], params["at_1"]) == (MONDAY, AT)
        # 좌표만 옮기고 온도는 그대로(23)라 kind 도 그대로 SETPOINT 다 — `_with` 가 새
        # 인스턴스를 만들 때 명시로 안 바꾼 칸은 옛 값을 그대로 이어받는다(S3).
        assert params["kind"] == "SETPOINT"
        assert params["rule"] is None

    def test_update_targets_the_old_coordinate_in_its_where(self):
        """WHERE 가 새 좌표면 방금 잠근 행이 아니라 아무것도 안 겨눈다(0행 UPDATE)."""
        repo, factory = _repo_with_zone(locked_row=_row(MONDAY, AT, 23))
        repo.update(
            store_id=STORE_ID,
            zone_id=ZONE_ID,
            iso_weekday=MONDAY,
            at=AT,
            mutate=lambda s: _with(s, iso_weekday=SATURDAY),
        )
        predicate = factory.statements[-1].split(" WHERE ")[1]
        assert "zone_schedules.zone_id = " in predicate
        assert "zone_schedules.iso_weekday = " in predicate
        assert "zone_schedules.at = " in predicate
        params = factory.compiled[-1].params
        assert params["iso_weekday_1"] == MONDAY, "WHERE 가 옮긴 뒤 좌표를 겨눴다"

    def test_update_carries_kind_from_the_replacement_instance_when_the_switch_turns_off(self):
        """설정 온도 ↔ 끄기를 오가는 편집이 이 슬롯의 정상 경로다(`move_and_set`).

        S3 — `kind` 가 독립 필드로 승격하고 `ZoneSchedule` 이 `frozen=True` 라, 콜백은
        `setpoint_c` 하나만 바꾸는 대입을 못 한다(대입 통로 자체가 없다). 콜백이 돌려주는
        **새 인스턴스**가 `kind=OFF`·`setpoint_c=None` 을 함께 들고 있어야 하고, 저장소는
        그 인스턴스의 값을 손으로 다시 계산하지 않고 그대로 SET 절에 싣는다.
        """
        repo, factory = _repo_with_zone(locked_row=_row(MONDAY, AT, 23))
        repo.update(
            store_id=STORE_ID,
            zone_id=ZONE_ID,
            iso_weekday=MONDAY,
            at=AT,
            # `_with` 가 `setpoint_c=None`·`rule=None` 조합에서 `kind=OFF` 를 스스로 고른다
            # (`ZoneSchedule.of_value` 와 같은 규칙) — 저장소는 그 결과를 그대로 싣는다.
            mutate=lambda s: _with(s, setpoint_c=None),
        )
        params = factory.compiled[-1].params
        assert params["setpoint_c"] is None
        assert params["kind"] == "OFF"
        assert params["rule"] is None

    def test_update_returns_what_the_database_read_back(self):
        repo, _ = _repo_with_zone(locked_row=_row(MONDAY, AT, 23), read_back=_row(MONDAY, AT, 24))
        updated = repo.update(
            store_id=STORE_ID,
            zone_id=ZONE_ID,
            iso_weekday=MONDAY,
            at=AT,
            mutate=lambda s: _with(s, setpoint_c=24),
        )
        assert updated == _schedule(MONDAY, AT, 24)

    def test_delete_narrows_to_the_coordinate(self):
        """존 축 하나로 지우면 그 존의 시간표가 통째로 사라진다 — 좌표 셋이 다 술어에 있어야 한다."""
        repo, factory = _repo_with_zone(deleted_row=_row(MONDAY, AT, 23))
        _call_delete(repo)
        assert len(factory.statements) == 2, f"문장이 둘이 아니다 — {factory.statements}"
        removal = factory.statements[1]
        assert removal.startswith("DELETE FROM zone_schedules")
        assert "zone_schedules.zone_id = " in removal
        assert "zone_schedules.iso_weekday = " in removal, "삭제가 존 축으로 넓어졌다 — 시간표가 통째로 진다"
        assert "zone_schedules.at = " in removal
        assert set(factory.compiled[1].params.values()) == {ZONE_ID, MONDAY, AT}

    def test_delete_reads_the_removed_row_back_in_the_same_statement(self):
        """**지운 값을 되읽는 문장이 지우는 문장 그 자체다.**

        따로 SELECT 하면 그 읽기가 존 락 앞일 수 있고(지우기가 요청의 첫 편집인 경우), 읽은
        값과 지운 값이 갈려 이력이 존재한 적 없는 값을 *"이 값이던 것을 지웠다"* 로 싣는다.
        `RETURNING` 이 빠지면 부르는 쪽이 다시 그 미리 읽기로 돌아간다.
        """
        repo, factory = _repo_with_zone(deleted_row=_row(MONDAY, AT, 23))
        _call_delete(repo)
        assert len(factory.statements) == 2, f"삭제 앞뒤로 문장이 늘었다 — {factory.statements}"
        assert "RETURNING" in factory.statements[1]
        assert not any(s.startswith("SELECT zone_schedules") for s in factory.statements), (
            "지운 값을 별도 SELECT 로 읽었다 — 그 읽기는 락 앞일 수 있다"
        )

    def test_delete_is_a_hard_delete(self):
        """소프트 삭제가 아니다(D5 와 갈리는 자리) — 되돌릴 값은 이력이 든다."""
        repo, factory = _repo_with_zone(deleted_row=_row(MONDAY, AT, 23))
        _call_delete(repo)
        assert not any(s.startswith("UPDATE") for s in factory.statements), (
            "DELETE 자리에 UPDATE 가 나갔다 — 딱지를 붙이는 삭제로 바뀌었다"
        )


class TestCoordinateConflictsAreValueErrors:
    """좌표 충돌은 부재가 아니라 **사장님이 실제로 하는 편집**이라 값으로 못 접는다.

    같은 시각에 전환점 둘을 세우려는 시도라, `None` 으로 접으면 성공과 안 갈린다. 그리고
    그 판정이 `IntegrityError` 를 잡아 옮기는 것이 **아니라는** 것도 함께 잰다 — PK 위반이
    나면 그 트랜잭션은 주변 `UnitOfWork` 경계까지 함께 죽고, 잡아서 옮겨 봐야 되살아나지
    않는다. 그래서 존 락 안에서 선판정 문장이 먼저 나가야 한다.
    """

    def test_create_raises_when_the_coordinate_is_taken(self):
        repo, factory = _repo_with_zone(taken=True)
        with pytest.raises(ValueError) as caught:
            _call_create(repo)
        # pydantic 의 `ValidationError` 도 `ValueError` 라, 어느 쪽인지는 타입으로 가른다.
        assert type(caught.value) is ValueError
        assert len(factory.statements) == 2, f"선판정 뒤에 INSERT 가 나갔다 — {factory.statements}"
        assert not any(s.startswith("INSERT") for s in factory.statements)

    def test_update_raises_when_the_callback_moves_onto_a_taken_coordinate(self):
        repo, factory = _repo_with_zone(locked_row=_row(MONDAY, AT, 23), taken=True)
        with pytest.raises(ValueError) as caught:
            repo.update(
                store_id=STORE_ID,
                zone_id=ZONE_ID,
                iso_weekday=MONDAY,
                at=AT,
                mutate=lambda s: _with(s, at=MOVED_AT),
            )
        assert type(caught.value) is ValueError
        assert not any(s.startswith("UPDATE") for s in factory.statements), (
            "충돌을 알고도 UPDATE 를 냈다 — 그 문장이 PK 위반으로 트랜잭션을 죽인다"
        )

    def test_an_in_place_edit_does_not_collide_with_itself(self):
        """좌표가 그대로면 선판정을 **안 한다** — 하면 자기 행이 잡혀 온도 편집이 전부 충돌이 된다.

        `taken=True` 인 DB 에서도 이 편집은 통과해야 한다. 그것이 *"옮겼을 때만 본다"* 는
        구현(`moved`)의 관측 가능한 표면이다.
        """
        repo, factory = _repo_with_zone(locked_row=_row(MONDAY, AT, 23), taken=True)
        updated = repo.update(
            store_id=STORE_ID,
            zone_id=ZONE_ID,
            iso_weekday=MONDAY,
            at=AT,
            mutate=lambda s: _with(s, setpoint_c=24),
        )
        assert updated is not None
        assert len(factory.statements) == 3, f"제자리 편집에 선판정이 끼었다 — {factory.statements}"
        assert factory.statements[-1].startswith("UPDATE zone_schedules SET")


class TestUpdateFeedsTheLockedValueToTheCallback:
    """(2)단계 — 잠근 행을 **저장값 그대로** 엔티티로 복원해 콜백에 먹인다.

    복원을 건너뛰고 인자로 받은 좌표만 들고 콜백을 부르면, 피드백 조정(`setpoint_c` 를
    ±1℃ 미는 편집)이 무엇에서 밀지를 모른다 — 그 기준값이 이 복원에서만 나온다.
    """

    def test_the_callback_sees_the_stored_row(self):
        seen: list[ZoneSchedule] = []
        repo, _ = _repo_with_zone(locked_row=_row(MONDAY, AT, 23))
        repo.update(
            store_id=STORE_ID,
            zone_id=ZONE_ID,
            iso_weekday=MONDAY,
            at=AT,
            mutate=lambda s: seen.append(s) or s,
        )
        assert seen == [_schedule(MONDAY, AT, 23)], "콜백이 받은 것이 잠근 행이 아니다"

    def test_an_off_transition_reaches_the_callback_as_none(self):
        """`setpoint_c is None` 이 곧 "끄기" 다 — 표시 판정으로 접으면 끄기가 온도가 된다."""
        seen: list[ZoneSchedule] = []
        repo, _ = _repo_with_zone(locked_row=_row(SATURDAY, MOVED_AT, None))
        repo.update(
            store_id=STORE_ID,
            zone_id=ZONE_ID,
            iso_weekday=SATURDAY,
            at=MOVED_AT,
            mutate=lambda s: seen.append(s) or s,
        )
        assert seen[0].setpoint_c is None

    def test_a_callback_that_breaks_the_range_emits_no_update(self):
        """무엇이 옳은지는 새 인스턴스 구성이 판정한다 — 거절이 그 구성 자리에서 나고
        문장은 안 나간다.

        S3 — `ZoneSchedule` 이 `frozen=True` 라 제자리 대입이 없다. 콜백(`_with`)이 범위
        밖 값으로 새 인스턴스를 만들려 하면 생성자가 그 자리에서 거절하고, 저장소는 그
        판정의 사본을 SET 절에 두지 않는다.
        """
        repo, factory = _repo_with_zone(locked_row=_row(MONDAY, AT, 23))
        with pytest.raises(ValidationError):
            repo.update(
                store_id=STORE_ID,
                zone_id=ZONE_ID,
                iso_weekday=MONDAY,
                at=AT,
                mutate=lambda s: _with(s, setpoint_c=99),
            )
        assert not any(s.startswith("UPDATE") for s in factory.statements), (
            "범위 밖 값이 SET 절까지 갔다 — DB CHECK 가 막아도 그때는 트랜잭션이 죽는다"
        )


class TestTheReadSlotJoinsTheSurroundingTransaction:
    """`find_all` 이 주변 경계에 **합류한다** — 이 어댑터가 여는 예외다.

    확장(`ExpandFeedbackUsecase`)이 여기서 읽은 목록으로 **무엇을 고칠지 정하고**, 시간표
    편집(`SaveZoneScheduleUsecase`)은 같은 경계 안에서 방금 쓴 것을 되읽어 응답에 싣는다.
    읽기와 쓰기가 다른 트랜잭션이면 쓰기 셋이 잡는 존 락은 쓰기만 줄 세우고, 줄 뒤에서
    깨어난 판정은 그 사이에 저장된 남의 저장을 못 본 채 고칠 좌표를 고른다.

    **경계 밖 호출자의 동작은 안 바뀐다** — 그때는 `read_tx()` 가 자기 세션을 연다. 그
    사실도 아래에서 함께 잰다.
    """

    def test_find_all_borrows_the_ambient_session(self):
        repo, factory = _repo()
        with write_tx(factory):
            repo.find_all(store_id=STORE_ID, zone_id=ZONE_ID)
        assert len(factory.opened) == 1, (
            "조회가 자기 세션을 열었다 — 확장의 판정과 쓰기가 두 트랜잭션으로 갈린다"
        )

    def test_find_all_opens_its_own_session_outside_a_boundary(self):
        repo, factory = _repo()
        repo.find_all(store_id=STORE_ID, zone_id=ZONE_ID)
        assert len(factory.opened) == 1, "경계 밖인데 세션을 안 열었다"


# 상한 25 이상 → 23도. 복원 매핑을 재는 아래 클래스가 쓴다.
_SAMPLE_RULE = ZoneScheduleRule(
    rules=[
        RuleCondition(
            id="high-temp",
            comparison=RuleComparison.AT_LEAST,
            threshold_c=25,
            action=RuleAction.SETPOINT,
            setpoint_c=23,
        )
    ]
)


class TestScheduleRestorationReadsKindAndRule:
    """S5 검수 3-가 — `_schedule(row)` 복원 매핑을 **unit** 으로 직접 잰다.

    이 매핑을 재는 자리가 지금까지 통합 테스트 3건뿐이고 unit 이 0건이었다(SET 절을 재는
    형제 자리 — `test_update_sets_the_coordinate_columns_too` 등 — 는 발행 SQL 만 보고
    복원 자체는 대칭 SETPOINT 행으로만 우회해서 지난다). 로컬에서 `TEMPIO_REQUIRE_DB=1`
    없이 돌리면 이 복원 회귀는 전량 초록으로 지나가는데, 이게 이 판에서 **결과가 가장
    나쁜 회귀**다 — `RULE` 행이 `OFF` 로 복원되면 발사기가 규칙 구간마다 에어컨을 끈다.

    `PostgresZoneScheduleRepository._schedule` 은 `@staticmethod` 라 세션이나 DB 없이
    행 딕셔너리 하나로 직접 부를 수 있다 — 그 문 앞에서 잡는 것이 이 클래스의 요점이다.
    """

    def test_RULE_행이_RULE로_복원된다(self):
        row = _row(MONDAY, AT, None, rule=_SAMPLE_RULE.model_dump(mode="json"))

        restored = PostgresZoneScheduleRepository._schedule(row)

        assert restored.kind is ScheduleKind.RULE, "RULE 행이 kind 를 잃으면 발사기가 그 구간을 끈다"
        assert restored.setpoint_c is None
        assert restored.rule == _SAMPLE_RULE

    def test_OFF_행이_OFF로_복원된다(self):
        row = _row(MONDAY, AT, None)

        restored = PostgresZoneScheduleRepository._schedule(row)

        assert restored.kind is ScheduleKind.OFF
        assert restored.rule is None

    def test_SETPOINT_행이_SETPOINT로_복원된다(self):
        row = _row(MONDAY, AT, 23)

        restored = PostgresZoneScheduleRepository._schedule(row)

        assert restored.kind is ScheduleKind.SETPOINT
        assert restored.setpoint_c == 23
        assert restored.rule is None
