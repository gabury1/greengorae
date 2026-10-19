"""정본 CRUD 슬롯의 **시그니처 자체**를 계약으로 재는 래칫.

CI 에 정적 타입체커가 없다(dev 의존성 = pytest·pytest-asyncio·import-linter·ruff).
그래서 `store_id: UUID | AnyStore` 는 문서일 뿐이고, fail-open 을 실제로 막는 것은
**키워드 전용 + 기본값 부재 → 런타임 TypeError** 다. 이 파일이 그 강제를 잰다.

선례: tests/unit/test_aircon_entity.py 의 "비울 수 있는 필드는 이 경로에 없다"
(시그니처를 계약으로 재는 테스트).
"""

import inspect
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy.dialects import postgresql

from app.core.domain.models.device.aircon import Aircon
from app.core.adapters.outbound.persistence.repositories.postgres_aircon_repository import (
    PostgresAirconRepository,
)
from app.core.adapters.outbound.persistence.write_tx import write_tx
from app.core.ports.repositories.aircon_repository import AirconRepository
from app.core.ports.repositories.store_scope import ANY_STORE
from tests.conftest import FakeDeviceRepository, make_aircon


# ---------------------------------------------------------------------------
# 발행 SQL 을 기록하는 대역 — 거울: tests/unit/test_node_repository_contract.py
# ---------------------------------------------------------------------------


class _Result:
    def __init__(self, rows):
        self.rows = rows

    def mappings(self):
        return self

    def first(self):
        return self.rows[0] if self.rows else None

    def one_or_none(self):
        return self.rows[0] if self.rows else None


class _RecordingSession:
    """발행된 statement 를 순서대로 모으고, 미리 정한 행을 돌려주는 Session 대역."""

    def __init__(self, script):
        self.script = list(script)
        self.statements: list[Any] = []

    def execute(self, statement, params=None):
        self.statements.append(statement)
        index = len(self.statements) - 1
        return _Result(self.script[index] if index < len(self.script) else [])

    def commit(self):
        return None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return None


class _SessionFactory:
    def __init__(self, session):
        self.session = session

    def __call__(self):
        return self.session


def _sql(statement) -> str:
    return str(statement.compile(dialect=postgresql.dialect()))


def _find_statement(**kwargs) -> str:
    """`find` 이 실제로 발행한 SELECT 를 문자열로 돌려준다(행은 0행 대본)."""
    session = _RecordingSession([[]])
    repo = PostgresAirconRepository(_SessionFactory(session))
    repo.find(**kwargs)
    assert len(session.statements) == 1, "R 슬롯이 한 문장이 아니다"
    return _sql(session.statements[0])


class TestStoreScopeIsNotFailOpen:
    """`store_id` 에 기본값을 주면 `find(id)` 가 조용히 전역 조회가 된다."""

    @pytest.mark.parametrize("owner", [AirconRepository, PostgresAirconRepository])
    def test_find_requires_store_id_explicitly(self, owner):
        param = inspect.signature(owner.find).parameters["store_id"]
        assert param.default is inspect.Parameter.empty, (
            "store_id 에 기본값을 주면 fail-closed 가 fail-open 으로 뒤집힌다"
        )
        assert param.kind is inspect.Parameter.KEYWORD_ONLY, (
            "위치인자로 두면 순서를 헷갈려 aircon_id 자리에 store_id 가 들어간다"
        )

    @pytest.mark.parametrize("owner", [AirconRepository, PostgresAirconRepository])
    def test_update_requires_store_id_explicitly(self, owner):
        param = inspect.signature(owner.update).parameters["store_id"]
        assert param.default is inspect.Parameter.empty
        assert param.kind is inspect.Parameter.KEYWORD_ONLY

    @pytest.mark.parametrize("owner", [AirconRepository, PostgresAirconRepository])
    def test_delete_requires_store_id_explicitly(self, owner):
        """삭제도 U 와 같은 등급 — 경계가 술어로 들어가려면 먼저 인자로 있어야 한다."""
        param = inspect.signature(owner.delete).parameters["store_id"]
        assert param.default is inspect.Parameter.empty, (
            "기본값을 주면 매장 술어 없는 삭제가 타입체크를 통과하며 조용히 전역이 된다"
        )
        assert param.kind is inspect.Parameter.KEYWORD_ONLY

    @pytest.mark.parametrize("owner", [AirconRepository, PostgresAirconRepository])
    @pytest.mark.parametrize("slot", ["find", "update", "delete"])
    def test_scope_comes_first(self, owner, slot):
        """경계가 맨 앞이다 — 근거는 `ports/repositories/store_scope.py` 의 "인자 순서" 절.

        `self` 를 뺀 첫 인자가 `store_id` 여야 한다. 뒤로 밀리면 그 앞에 위치 인자를 둘 수
        있게 되어(파이썬은 키워드 전용을 위치 인자 뒤에만 허용한다) "이 슬롯의 인자는
        전부 키워드 전용" 이라는 성질이 조용히 깨진다.
        """
        names = [n for n in inspect.signature(getattr(owner, slot)).parameters if n != "self"]
        assert names[0] == "store_id", f"{slot}: 경계가 맨 앞이 아니다 — {names}"

    def test_delete_does_not_accept_any_store(self):
        """쓰기에는 `AnyStore` arm 이 없다 — 경계 없는 삭제를 필요로 하는 호출자가 0건이다."""
        annotation = inspect.signature(AirconRepository.delete).parameters["store_id"].annotation
        assert "AnyStore" not in str(annotation)

    def test_calling_delete_without_a_scope_is_a_runtime_error(self):
        repo = FakeDeviceRepository()
        with pytest.raises(TypeError):
            repo.delete(aircon_id=uuid4())

    def test_calling_find_without_a_scope_is_a_runtime_error(self):
        """전역 조회를 하려면 `ANY_STORE` 를 **말해야** 한다 — 생략은 못 한다."""
        repo = FakeDeviceRepository()
        with pytest.raises(TypeError):
            repo.find(aircon_id=uuid4())

    def test_update_does_not_accept_any_store(self):
        """쓰기에는 `AnyStore` arm 이 없다 — 경계 없는 갱신을 필요로 하는 호출자가 0건이다."""
        annotation = inspect.signature(AirconRepository.update).parameters["store_id"].annotation
        assert "AnyStore" not in str(annotation)


class TestFindTakesTheLockAsAnArgument:
    """R 정본이 락 여부를 인자로 받는다 — 락은 SQL 을 아는 쪽만 정할 수 있어서다.

    포트가 인자를 받고도 구현이 무시하면(`if for_update:` 가지를 지우거나
    `.with_for_update()` 를 빠뜨리면) 시그니처 검사만으로는 안 잡힌다. 그래서 여기서는
    **발행되는 문장**을 본다.
    """

    @pytest.mark.parametrize("owner", [AirconRepository, PostgresAirconRepository])
    def test_the_lock_is_off_by_default(self, owner):
        """기본값이 `False` 라 호출부 계약이 안 바뀐다 — 켜는 것은 부르는 쪽 판단이다."""
        param = inspect.signature(owner.find).parameters["for_update"]
        assert param.default is False
        assert param.kind is inspect.Parameter.KEYWORD_ONLY

    def test_the_default_read_does_not_lock(self):
        statement = _find_statement(store_id=uuid4(), aircon_id=uuid4())
        assert "FOR UPDATE" not in statement, "안 켰는데 잠갔다 — 읽고 끝낼 자리가 행을 쥔다"

    def test_turning_it_on_emits_for_update(self):
        statement = _find_statement(store_id=uuid4(), aircon_id=uuid4(), for_update=True)
        assert "FOR UPDATE" in statement, "포트가 인자를 받고도 구현이 안 잠근다 — 켠 호출자는 잠근 줄 안다"

    def test_the_lock_is_orthogonal_to_the_store_scope(self):
        """`ANY_STORE` 와 함께 켜도 잠긴다 — 경계 인자와 락 인자는 서로 다른 축이다."""
        statement = _find_statement(store_id=ANY_STORE, aircon_id=uuid4(), for_update=True)
        assert "FOR UPDATE" in statement
        # 반환 컬럼 목록에도 store_id 가 있으므로 술어만 본다.
        assert "store_id" not in statement.split("WHERE", 1)[1], "ANY_STORE 인데 매장 술어가 걸렸다"

    def test_the_write_slots_do_not_take_it(self):
        """락 여부를 고를 수 있는 것은 R 뿐이다 — U·D 는 자기 락을 항상 건다.

        쓰기 슬롯에 이 인자가 생기면 "안 잠그고 고치는" 호출이 문법적으로 가능해지고,
        그 순간 두 슬롯이 지키던 TOCTOU 없음이 호출부 선택으로 내려간다.
        """
        for slot in ("update", "delete"):
            assert "for_update" not in inspect.signature(getattr(AirconRepository, slot)).parameters

    def test_the_fake_takes_it_too(self):
        """대역이 시그니처에서 빠지면 켜는 호출부가 생기는 날 대역 밑에서만 터진다."""
        param = inspect.signature(FakeDeviceRepository.find).parameters["for_update"]
        assert param.default is False


class TestSlotsWithNoOccupantAreNotDeclared:
    """점유자 0인 슬롯은 다음 사람이 집어드는 함정이다 — 선언하지 않는다."""

    @pytest.mark.parametrize("slot", ["find_by", "find_all"])
    def test_empty_slot_is_absent(self, slot):
        assert not hasattr(AirconRepository, slot), (
            f"`{slot}` 은 이번 판에서 점유자가 0이다. 완결성을 이유로 만들지 말 것(설계문서 배치표 1)."
        )

    def test_delete_is_the_single_delete_path(self):
        # 3단계 착지: `delete_aircon` → 원자 `decommission`(자식 노드 해제 흡수) →
        # 정본 D `delete`(2026-08-02). 삭제 경로가 둘이 되면 매장 술어 없는 쪽이 다시
        # 불리므로, 이 슬롯 말고 다른 삭제 이름이 자라지 않는지도 함께 잰다.
        assert hasattr(AirconRepository, "delete")
        grown = [
            name
            for name in dir(AirconRepository)
            if not name.startswith("_") and name != "delete" and ("delete" in name or "remove" in name)
        ]
        assert grown == [], f"삭제 경로가 늘었다: {grown}"


class TestAdapterActuallyImplementsEverySlot:
    """Protocol 명시 상속(`class PostgresAirconRepository(AirconRepository)`)의 함정.

    포트에서 이름을 바꾸고 어댑터에서 안 바꾸면 **상속된 `...` 본문이 None 을 조용히
    반환**하며 isinstance 검사도 통과한다. 그래서 "자기 클래스가 직접 정의했나"를 잰다.
    """

    @pytest.mark.parametrize("slot", ["create", "find", "update", "delete"])
    def test_slot_is_defined_by_the_adapter_itself(self, slot):
        assert slot in PostgresAirconRepository.__dict__, (
            f"`{slot}` 이 포트에서 상속만 되고 있다 — 호출하면 None 이 조용히 돌아온다"
        )

    def test_old_names_are_gone_everywhere(self):
        for stale in (
            "insert_aircon",
            "update_aircon",
            "find_aircon",
            "find_aircon_by_id",
            # 정본 D `delete` 가 흡수했다. 남겨두면 매장 술어 없는 삭제 경로가 산다.
            "delete_aircon",
            # 그 D 의 직전 이름(원자). 어댑터·대역에 남으면 포트가 안 부르는 삭제
            # 경로가 하나 더 사는 셈이고, 이름만 바꾼 판에서 그게 실제로 일어난다.
            "decommission",
        ):
            assert not hasattr(AirconRepository, stale)
            assert not hasattr(PostgresAirconRepository, stale)
            assert not hasattr(FakeDeviceRepository, stale)

    def test_fake_satisfies_the_port(self):
        assert isinstance(FakeDeviceRepository(), AirconRepository)


class TestEntityNoLongerCarriesFieldLists:
    """`fields: dict` 경로가 사라지면서 딸린 문자열 튜플도 사라진다.

    거울: tests/unit/test_store_profile.py — 같은 전환을 `Store` 가 먼저 했다.
    """

    @pytest.mark.parametrize("attr", ["MUTABLE_FIELDS", "NON_CLEARABLE_FIELDS"])
    def test_field_list_is_gone(self, attr):
        assert not hasattr(Aircon, attr), (
            "목록을 따로 들면 그 목록만 읽고 이 타입을 우회할 수 있다 — 파라미터로 두면 우회할 자리가 없다"
        )

    def test_value_limits_stay_on_the_entity(self):
        # 길이·범위의 정본은 계속 엔티티다 — 인바운드 DTO 가 이 둘을 읽는다.
        assert Aircon.LENGTH_LIMITS["name"] == (1, 100)
        assert Aircon.RATED_KW_LIMITS[0] > 0


class TestFakeUpdateRollsBackOnCallbackFailure:
    """콜백이 예외를 내면 저장소가 안 더러워진다 — 실 어댑터의 롤백을 fake 도 흉내낸다."""

    def test_failed_mutate_leaves_the_stored_entity_untouched(self):
        repo = FakeDeviceRepository()
        store_id = uuid4()
        aircon = make_aircon(store_id, name="홀")
        repo.aircons[aircon.id] = aircon

        def _boom(a):
            a.change_profile(name="바뀐이름", now=a.updated_at)
            raise RuntimeError("콜백 중간 실패")

        with pytest.raises(RuntimeError):
            repo.update(store_id=store_id, aircon_id=aircon.id, mutate=_boom)

        assert repo.aircons[aircon.id].name == "홀"


class TestFindJoinsTheAmbientTransaction:
    """`find` 는 열린 쓰기 경계가 있으면 그 세션으로 읽는다 — 자기 세션을 따로 열지 않는다."""

    def test_find_reuses_the_open_write_session(self):
        opened: list = []

        def factory():
            session = _RecordingSession([[]])
            opened.append(session)
            return session

        repo = PostgresAirconRepository(factory)
        with write_tx(factory) as session:
            repo.find(store_id=uuid4(), aircon_id=uuid4())
            assert opened == [session], "find 가 주변 트랜잭션 밖에서 자기 세션을 열었다"
