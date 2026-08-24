"""Zone 정본 슬롯의 **시그니처 자체**와 발행 SQL 을 계약으로 재는 래칫.

CI 에 정적 타입체커가 없다(dev 의존성 = pytest·pytest-asyncio·import-linter·ruff).
그래서 `store_id: UUID` 는 문서일 뿐이고, 계약을 실제로 지키는 것은 **키워드 전용 +
기본값 부재 → 런타임 TypeError** 와, 아래 `_RecordingSessionFactory` 가 읽어내는 **발행된
SQL** 이다.

거울: tests/unit/test_device_repository_contract.py.
Zone 에만 있는 항목이 넷이다.

- **`find_by` 를 안 연다.** 자연키로 보이는 `(store_id, lower(name))` 이 **부분** UNIQUE 라
  단건 보장이 없다 — 그 슬롯이 *생기면* 안 되고, 그것을 여기서 잰다(래칫이 뒤집힌 자리).
- **경계에 `ANY_STORE` arm 이 없다.** 형제 에어컨 포트는 전역 조회를 여는데 존엔 호출자가
  0이라 안 연다. 열려 있으면 다음 사람이 그것으로 경계를 건너뛴다.
- **부재가 예외가 아니라 값이다.** 어휘(`ZoneErrorCode`)가 없어서가 아니라, 부재를 그 어휘로
  옮기는 자리를 한 층 위(창구)로 골랐기 때문이다 — 그 선택을 여기서 못박는다
  (`TestAbsenceIsAValueNotAnException` 이 그 경위와 근거를 진다).
- **배정 슬롯이 없다.** 존↔에어컨이 1:N 이라 배정은 `aircons` 정본
  (`AirconRepository.update`)의 UPDATE 한 문장이고, 문장이 하나면 그 자체로 원자적이다 —
  여기 원자 슬롯이 생기면 존 저장소가 남의 테이블을 쓰기 경로로 만지게 된다. 그 슬롯이
  *생기면* 안 되고, 그것을 아래에서 잰다(래칫이 뒤집힌 자리).
"""

import inspect
import re
from datetime import datetime, timezone
from uuid import UUID

import pytest
from sqlalchemy.dialects import postgresql

from app.core.adapters.outbound.persistence.repositories.postgres_zone_repository import (
    PostgresZoneRepository,
)
from app.core.adapters.outbound.persistence.write_tx import write_tx
from app.core.domain.models.zone.zone import Zone
from app.core.ports.repositories.zone_repository import ZoneRepository


STORE_ID = UUID("019700ff-0000-7000-8000-0000000000a1")
ZONE_ID = UUID("019700ff-0000-7000-8000-0000000000b1")
_NOW = datetime(2026, 8, 14, 0, 0, 0, tzinfo=timezone.utc)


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
        self.statements.append(" ".join(str(statement).split()))
        # 바인딩된 **값**은 문장 문자열에 안 남는다(`:store_id_1`). 값이 술어에 실제로
        # 들어갔는지는 컴파일 결과로만 보인다.
        self.compiled.append(statement.compile())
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


def _repo() -> tuple[PostgresZoneRepository, _RecordingSessionFactory]:
    factory = _RecordingSessionFactory()
    return PostgresZoneRepository(factory), factory


_ALL_SLOTS = ["create", "find", "find_all", "update", "delete"]
_BOUNDARY_SLOTS = ["find", "find_all", "update", "delete"]


class TestSlotSetIsExactlyTheContract:
    """포트 슬롯 집합 == 어댑터 공개 메서드 집합(**등식**).

    등식이 없으면 어댑터에 편의 메서드가 공개로 하나 늘어도 아무도 안 잡고, 그 순간
    "포트가 계약의 전부"라는 성질이 조용히 깨진다.
    """

    def test_port_declares_exactly_the_slots_we_opened(self):
        slots = frozenset(getattr(ZoneRepository, "__protocol_attrs__"))
        assert slots == frozenset(_ALL_SLOTS)

    def test_adapter_public_methods_equal_the_port_slots(self):
        public = frozenset(
            name
            for name in dir(PostgresZoneRepository)
            if not name.startswith("_") and callable(getattr(PostgresZoneRepository, name, None))
        )
        assert public == frozenset(_ALL_SLOTS), (
            f"어댑터 공개 메서드가 포트 슬롯과 다르다 — 남는 것 {sorted(public - set(_ALL_SLOTS))}, "
            f"빠진 것 {sorted(set(_ALL_SLOTS) - public)}. 내부용은 `_` 접두로 둔다"
        )

    @pytest.mark.parametrize("slot", _ALL_SLOTS)
    def test_slot_is_defined_by_the_adapter_itself(self, slot):
        """Protocol 명시 상속의 함정 — 포트에서 이름을 바꾸고 어댑터에서 안 바꾸면
        **상속된 `...` 본문이 None 을 조용히 반환**하며 isinstance 검사도 통과한다."""
        assert slot in PostgresZoneRepository.__dict__, (
            f"`{slot}` 이 포트에서 상속만 되고 있다 — 호출하면 None 이 조용히 돌아온다"
        )

    def test_the_adapter_satisfies_the_port(self):
        repo, _ = _repo()
        assert isinstance(repo, ZoneRepository)

    def test_there_is_no_find_by_slot(self):
        """`(store_id, lower(name))` 은 **부분** UNIQUE 라 자연키가 아니다.

        `WHERE status = 'ACTIVE'` 밖의 행(접힌 존)은 같은 이름으로 여럿 공존한다 —
        그 키로 `find_by` 를 열면 반환형의 `| None` 이 거짓말이 되고, 두 번째 INACTIVE
        존이 생기는 날부터 둘 중 아무거나 돌아온다. 스키마와 맞대는 판정은
        `test_orm_conventions._CONDITIONAL_UNIQUE_INDEXES` 가 진다.
        """
        assert not hasattr(ZoneRepository, "find_by")
        assert not hasattr(PostgresZoneRepository, "find_by")

    def test_there_is_no_aircon_assignment_slot(self):
        """배정은 `aircons` 정본의 일이다 — 여기 슬롯이 서면 경계가 침범된다.

        존↔에어컨은 1:N 이고 그 관계는 `aircons.zone_id` 컬럼 하나다(관계 테이블이 없다).
        붙이고 떼는 것이 각각 UPDATE 한 문장이라 원자성을 위해 두 문장을 묶을 자리가
        없고, 그 문장을 내는 것은 `AirconRepository.update` 다. 전신은 전량 교체 슬롯
        (`replace_aircons`)이었는데 그것이 N:M 관계 테이블 시절의 모양이었다 — 그 슬롯이
        400 을 저장 뒤로 밀고(요청과 붙은 것의 차집합이 유일한 판정 재료였다) 해제에
        TOCTOU 창을 만들었다.
        """
        for name in ("replace_aircons", "assign_aircons", "attach_aircon", "detach_aircon"):
            assert not hasattr(ZoneRepository, name), f"`{name}` 이 섰다 — aircons 쓰기는 그 정본의 일이다"
            assert not hasattr(PostgresZoneRepository, name)

    def test_there_is_no_announce_slot(self):
        """존은 기기가 만들지 않는다 — 사람이 이름을 붙여 여는 공간이다.

        허브·노드 포트의 원자 `announce`(upsert)를 관례로 베껴 오면 그 순간 존이
        자동 생성 대상이 된다.
        """
        assert not hasattr(ZoneRepository, "announce")
        assert not hasattr(PostgresZoneRepository, "announce")


class TestTheStoreBoundaryIsMandatoryAndComesFirst:
    """경계는 맨 앞·키워드 전용·기본값 없음 — 빼먹는 것이 문법적으로 불가능해야 한다."""

    @pytest.mark.parametrize("owner", [ZoneRepository, PostgresZoneRepository])
    @pytest.mark.parametrize("slot", _BOUNDARY_SLOTS)
    def test_scope_is_keyword_only_and_has_no_default(self, owner, slot):
        param = inspect.signature(getattr(owner, slot)).parameters["store_id"]
        assert param.kind is inspect.Parameter.KEYWORD_ONLY, f"{slot}: 위치인자로 두면 순서로 세게 된다"
        assert param.default is inspect.Parameter.empty, (
            f"{slot}: 경계에 기본값을 주면 경계를 빠뜨린 호출이 문법적으로 가능해진다 — fail-open"
        )

    @pytest.mark.parametrize("owner", [ZoneRepository, PostgresZoneRepository])
    @pytest.mark.parametrize("slot", _BOUNDARY_SLOTS)
    def test_the_boundary_is_the_first_argument(self, owner, slot):
        names = [n for n in inspect.signature(getattr(owner, slot)).parameters if n != "self"]
        assert names[0] == "store_id", f"{slot}: 경계가 맨 앞이 아니다 — {names}"

    @pytest.mark.parametrize("slot", _BOUNDARY_SLOTS)
    def test_the_boundary_has_no_any_store_arm(self, slot):
        """전역 조회를 안 연다 — 오늘 호출자가 0이고, 열려 있으면 그것으로 경계를 건너뛴다.

        형제 에어컨 포트는 `UUID | AnyStore` 로 열려 있다(노드→에어컨 역참조라는 실제
        내부 경로가 있다). 여기 그 arm 이 생기는 날은 그 호출자가 생긴 날이어야 한다.
        """
        annotation = str(inspect.signature(getattr(ZoneRepository, slot)).parameters["store_id"].annotation)
        assert "AnyStore" not in annotation, f"{slot}: 경계에 전역 arm 이 생겼다 — 호출자를 먼저 대라"

    def test_calling_find_without_the_boundary_is_a_runtime_error(self):
        """정적 타입체커가 없으므로 실제 강제력은 런타임 TypeError 다."""
        repo, _ = _repo()
        with pytest.raises(TypeError):
            repo.find(zone_id=ZONE_ID)

    def test_create_takes_the_entity(self):
        """C 는 스칼라가 아니라 엔티티를 받는다 — 값 조립이 저장소로 새면 규칙이 갈린다."""
        for owner in (ZoneRepository, PostgresZoneRepository):
            names = [n for n in inspect.signature(owner.create).parameters if n != "self"]
            assert names == ["zone"]


class TestForUpdateIsAnArgumentAndReachesTheSql:
    """R 정본의 `for_update` — 인자를 받고도 구현이 무시하면 계약이 문서에만 산다."""

    @pytest.mark.parametrize("owner", [ZoneRepository, PostgresZoneRepository])
    def test_for_update_is_keyword_only_and_defaults_to_false(self, owner):
        param = inspect.signature(owner.find).parameters["for_update"]
        assert param.kind is inspect.Parameter.KEYWORD_ONLY
        assert param.default is False, "기본값이 `False` 가 아니면 읽고 끝낼 호출까지 행을 잠근다"

    def test_find_emits_for_update_only_when_asked(self):
        repo, factory = _repo()

        repo.find(store_id=STORE_ID, zone_id=ZONE_ID)
        assert "FOR UPDATE" not in factory.statements[0], "안 물었는데 잠갔다"

        factory.statements.clear()
        repo.find(store_id=STORE_ID, zone_id=ZONE_ID, for_update=True)
        assert "FOR UPDATE" in factory.statements[0], (
            "포트가 `for_update` 를 받는데 SELECT 에 안 붙는다 — 계약이 문서에만 산다"
        )

    def test_find_all_does_not_take_the_argument(self):
        """목록 슬롯에는 없다 — 술어가 매장 하나뿐이라, 켜면 그 매장의 존을 전부 쥔다."""
        for owner in (ZoneRepository, PostgresZoneRepository):
            assert "for_update" not in inspect.signature(owner.find_all).parameters

    def test_the_zone_lock_is_no_key_update_not_for_update(self):
        """강도가 `FOR NO KEY UPDATE` 다 — 이 락을 켜는 호출부는 존을 **자물쇠로 쓴다**.

        되돌리기(`RevertScheduleChangeUsecase`)가 존 행을 고치려는 것이 아니라 같은 존을
        만지는 트랜잭션들을 줄 세우려고 잡는다. 그러면 같은 존을 잠그는 형제 슬롯
        (`PostgresZoneScheduleRepository._lock_zone` · `ZoneOperationModeRepository.schedule`)과
        같은 강도여야 한다 — `FOR UPDATE` 로 올리면 자식 FK INSERT 가 자동으로 잡는
        `FOR KEY SHARE` 와 충돌해, 그 INSERT 를 먼저 낸 트랜잭션이 이 락으로 올라오는
        경로(`comfort_feedback` → `create_feedback_usecase`)에서 `DeadlockDetected` →
        무번역 500 이 된다.

        **기본 dialect 로는 안 보인다.** `str(statement)` 는 강도를 안 렌더해 `FOR UPDATE`
        로만 나온다 — 위 `test_find_emits_for_update_only_when_asked` 가 강도 회귀를 못
        잡는 이유가 그것이고, 그래서 이 문장만 Postgres dialect 로 다시 렌더한다.
        """
        repo, factory = _repo()
        repo.find(store_id=STORE_ID, zone_id=ZONE_ID, for_update=True)
        locking = " ".join(str(factory.compiled[0].statement.compile(dialect=postgresql.dialect())).split())
        assert "FOR NO KEY UPDATE" in locking, f"존 락 강도가 내려갔거나 올라갔다 — {locking}"
        # `FOR NO KEY UPDATE` 는 `FOR UPDATE` 를 부분문자열로 품지 않는다. 그래서 이 한 줄이
        # 강도 회귀(`with_for_update()`)를 그대로 잡는다.
        assert "FOR UPDATE" not in locking


class TestOnlyTheLockingBranchJoinsTheSurroundingTransaction:
    """이 어댑터가 여는 **유일한 합류 예외** — 잠그는 갈래만 `read_tx()` 로 연다.

    락은 세션이 닫히면 풀린다. 그래서 `for_update=True` 가 뜻을 가지려면 그 SELECT 가 주변
    경계의 세션에서 나야 하고, 그러지 않으면 호출부는 창이 닫힌 줄 알면서 안 닫힌 채로
    간다 — 락을 안 켠 것보다 나쁘다.

    **나머지 읽기는 안 따라간다.** 안 따라간다는 것 자체가 계약이라 여기서 잰다: 합류가
    번지면 `UnitOfWork` 안의 조회가 조용히 그 트랜잭션의 스냅샷을 보게 되고, 그 변화는
    호출부 어디에도 안 적힌다.
    """

    def test_the_locking_read_borrows_the_ambient_session(self):
        repo, factory = _repo()
        with write_tx(factory):
            repo.find(store_id=STORE_ID, zone_id=ZONE_ID, for_update=True)
        assert len(factory.opened) == 1, (
            "잠그는 읽기가 자기 세션을 열었다 — 그 락은 이 호출이 끝나며 풀려 아무 창도 안 닫는다"
        )

    def test_the_plain_read_still_opens_its_own_session(self):
        repo, factory = _repo()
        with write_tx(factory):
            repo.find(store_id=STORE_ID, zone_id=ZONE_ID)
        assert len(factory.opened) == 2, "안 잠그는 읽기까지 합류했다 — 예외가 번졌다"

    def test_find_all_still_opens_its_own_session(self):
        repo, factory = _repo()
        with write_tx(factory):
            repo.find_all(store_id=STORE_ID)
        assert len(factory.opened) == 2, "목록 조회까지 합류했다 — 예외가 번졌다"


class TestAbsenceIsAValueNotAnException:
    """부재를 `None`/`False` 로 말하는 것이 포트의 계약이다 — **번역은 창구가 진다.**

    2026-08-14 에 이 클래스의 전제가 한 번 바뀌었다. 전에는 *"존 전용 에러코드가 아직
    없어서 값으로 말한다 — `ZoneErrorCode` 가 서는 판에서 이 클래스가 통째로 뒤집혀야
    한다"* 였고, 그것을 지키는 함정이 아래 마지막 테스트였다. 에러코드는 창구 슬라이스에서
    섰고 함정은 제 일을 했다 — 그리고 **뒤집힌 곳은 포트가 아니라 창구**다.

    셋 중 하나를 고른 결과다:
      1. 포트·어댑터가 던진다(형제 `AirconRepository` 의 모양) — 슬롯 다섯 · 어댑터 ·
         conftest 대역 · 이 파일을 한 판에 뒤집어야 하는데, 그 대가로 사는 것이 없다.
      2. 라우터가 던진다(형제 `get_aircon_detail` 라우트의 모양) — 라우터가 *"업무 판정은
         하나도 지지 않는다"* 고 자기 docstring 에 적어 뒀다. 저쪽은 그 약속이 이미 깨진
         자리이고, 새 갈래가 베끼면 깨진 쪽이 다수가 된다.
      3. **유즈케이스가 던진다** — 골랐다. 근거의 정본은
         `app/core/application/zone/get_zone_detail_usecase.py` 모듈 docstring.

    그래서 아래 값-단언 **셋은 여전히 참이고 여전히 계약이다.** 다만 이제 그것이 "한시적"
    이라서가 아니라, 부재를 어휘로 옮기는 자리가 한 층 위라서다. 넷째 테스트는 값 단언이
    아니라 그 "한 층 위" 가 실제로 번역하는지를 재는 짝이다.
    """

    def test_find_returns_none_when_the_row_is_absent(self):
        repo, _ = _repo()
        assert repo.find(store_id=STORE_ID, zone_id=ZONE_ID) is None

    def test_update_returns_none_instead_of_raising(self):
        repo, factory = _repo()
        assert repo.update(store_id=STORE_ID, zone_id=ZONE_ID, mutate=lambda zone: None) is None
        # 락 SELECT 가 0행이라 UPDATE 까지 안 간다.
        assert len(factory.statements) == 1

    def test_delete_returns_false_instead_of_raising(self):
        repo, factory = _repo()
        assert repo.delete(store_id=STORE_ID, zone_id=ZONE_ID) is False
        assert len(factory.statements) == 1

    def test_the_translation_lives_in_the_usecase_not_in_the_port(self):
        """어휘는 섰고, 그것을 드는 자리는 창구다 — 위 셋이 왜 여전히 값인지의 짝이다.

        전신은 `test_no_zone_error_code_exists_yet`(에러코드가 서면 빨개지는 함정)이었다.
        그 함정이 발화한 판에서 답을 여기 굳힌다: 포트는 값으로 말하고, `ZONE_NOT_FOUND` 를
        던지는 것은 유즈케이스다. 어느 한쪽이 사라지면 — 어휘가 없어지거나, 유즈케이스가
        번역을 그만두거나 — 여기서 빨개진다.
        """
        import app.common.error as error_module
        from app.core.application.zone.zone.get_zone_detail_usecase import GetZoneDetailUsecase

        assert hasattr(error_module, "ZoneErrorCode"), (
            "존 전용 어휘가 사라졌다 — 없으면 부재를 남의 도메인 코드로 말하게 되고, 응답 "
            "`code` 에 매장·장비 어휘가 실려 나간다"
        )

        # 창구가 조회 포트를 직접 받으므로 대역도 그 포트 슬롯 이름을 쓴다.
        class _MissingZoneQueries:
            def find_zone_with_aircons(self, store_id, zone_id):
                return None

        with pytest.raises(error_module.AppException) as raised:
            GetZoneDetailUsecase(_MissingZoneQueries()).execute(STORE_ID, ZONE_ID)
        assert raised.value.error_code is error_module.ZoneErrorCode.ZONE_NOT_FOUND


class TestEmittedStatementsMatchTheContract:
    """발행 SQL 이 계약대로인지 — 시그니처만으로는 안 보이는 자리들."""

    def test_find_binds_both_predicates(self):
        repo, factory = _repo()
        repo.find(store_id=STORE_ID, zone_id=ZONE_ID)
        statement = factory.statements[0]
        assert "zones.id = " in statement
        assert "zones.store_id = " in statement, "경계 술어가 SQL 에 없다 — 타 매장 존이 딸려온다"
        assert set(factory.compiled[0].params.values()) == {ZONE_ID, STORE_ID}

    def test_find_all_scopes_to_the_store_and_orders_by_created_at(self):
        repo, factory = _repo()
        repo.find_all(store_id=STORE_ID)
        statement = factory.statements[0]
        assert "zones.store_id = " in statement
        assert "ORDER BY zones.created_at" in statement

    def test_update_locks_before_it_writes_and_scopes_both_statements(self):
        """(1) 락 SELECT → (4) 통짜 UPDATE. 두 문장 **모두** 매장 술어를 진다(TOCTOU)."""
        repo, factory = _repo()

        # 락 SELECT 가 0행이면 UPDATE 까지 못 간다 — 그래서 두 문장을 함께 보려면 첫
        # 결과가 행을 내야 한다. 그 자리는 실 DB 통합 테스트가 잰다
        # (`tests/integration/test_postgres_zone_repository_db.py`). 여기서는 첫 문장이
        # 잠그는 SELECT 이고 경계가 거기 걸린다는 것까지를 잰다.
        repo.update(store_id=STORE_ID, zone_id=ZONE_ID, mutate=lambda zone: None)
        assert len(factory.statements) == 1
        locking = factory.statements[0]
        assert locking.startswith("SELECT")
        assert "FOR UPDATE" in locking
        assert "zones.store_id = " in locking, "경계 판정이 락 밖에 있으면 그 사이가 TOCTOU 창이다"

    def test_delete_is_one_session(self):
        """배정 해제·피드백 귀속 해제·행 삭제가 **한 세션**이다 — 갈리면 그 사이가 FK 로 깨진다."""
        repo, factory = _repo()
        repo.delete(store_id=STORE_ID, zone_id=ZONE_ID)
        assert len(factory.opened) == 1, "존 삭제가 세션을 둘 이상 열었다 — 원자성이 깨진다"

    def test_delete_locks_the_zone_before_it_touches_aircons(self):
        """락이 배정 해제보다 먼저다 — 순서가 뒤집히면 FK(NO ACTION) 500 이 돌아온다."""
        repo, factory = _repo()
        repo.delete(store_id=STORE_ID, zone_id=ZONE_ID)
        assert len(factory.statements) == 1, "락 SELECT 가 0행인데 뒤 문장이 나갔다"
        assert factory.statements[0].startswith("SELECT")
        assert "FOR UPDATE" in factory.statements[0]
        assert "aircons" not in factory.statements[0], "락 순서가 zones → aircons 가 아니다"

    def test_create_names_every_column_and_lets_the_entity_bring_the_values(self):
        """식별자·시각·초기 상태는 엔티티가 들고 온다 — 어댑터가 만들지 않는다.

        `create` 는 `RETURNING` 행으로 엔티티를 **재구성**해 돌려주므로, 행이 0인 이 대역
        아래서는 그 재구성이 TypeError 로 터진다. 그것이 바로 이 슬롯이 입력 엔티티를
        그대로 돌려주지 않는다는 증거라, 예외를 잡되 발행된 문장을 그대로 잰다.
        """
        repo, factory = _repo()
        with pytest.raises(TypeError):
            repo.create(Zone.provision(store_id=STORE_ID, name="라운지", now=_NOW))

        statement = factory.statements[0]
        assert statement.startswith("INSERT INTO zones")
        assert "gen_random_uuid" not in statement, "식별자를 어댑터가 만들면 엔티티의 uuid7 이 버려진다"
        assert "now()" not in statement, "시각을 DB 시계로 찍으면 엔티티가 든 값이 버려진다"
        assert "RETURNING" in statement
        # 컬럼을 전부 이름으로 부른다 — 빠진 컬럼은 DB 기본값으로 태어나 엔티티 값이
        # 버려진다. 집합끼리 맞대는 정본 래칫은 `test_orm_conventions.test_insert_names_every_column`.
        bound = factory.compiled[0].params
        assert {"id", "store_id", "name", "status", "created_at", "updated_at"} <= set(bound)
        assert bound["status"] == "ACTIVE"


# ---------------------------------------------------------------------------- #
# 존을 가리키는 FK ↔ 삭제 슬롯이 내는 문장                                        #
# ---------------------------------------------------------------------------- #


class _LockHitResult(_Result):
    """락 SELECT 가 행을 문 결과 — 뒤 문장까지 발행시켜야 목록을 잴 수 있다."""

    rowcount = 1

    def one_or_none(self) -> dict:
        return {"id": ZONE_ID}


class _LockHitSession(_RecordingSession):
    def execute(self, statement, params=None) -> _LockHitResult:
        super().execute(statement, params)
        return _LockHitResult()


class _LockHitSessionFactory(_RecordingSessionFactory):
    def __call__(self) -> _LockHitSession:
        session = _LockHitSession(self.statements, self.compiled)
        self.opened.append(session)
        return session


def _statement_target(statement: str) -> str | None:
    """문장이 **어느 테이블을 상대하는가** — 문자열 포함 검사로는 못 가른다.

    `zone_schedules` 와 `zone_schedule_changes` 처럼 한쪽이 다른 쪽의 접두인 이름들이 있어,
    `"zone_schedules" in statement` 는 엉뚱한 문장을 맞다고 말한다.
    """
    match = re.match(r"^(?:UPDATE|DELETE FROM|INSERT INTO)\s+(\w+)", statement)
    return None if match is None else match.group(1)


def _zone_referencing_tables() -> dict[str, str]:
    """`\\d zones` 의 'Referenced by' 절을 ORM 쪽에서 읽은 사본.

    배럴(`orm/__init__.py`)을 통해 읽어야 전 엔티티가 `Base.metadata` 에 등록된 뒤다 —
    개별 모듈만 import 하면 아직 안 붙은 표가 목록에서 빠지고, 그러면 이 래칫이 **빠진
    것을 못 봤다는 이유로 초록**이 된다.
    """
    from app.core.adapters.outbound.persistence.orm import Base

    referencing: dict[str, str] = {}
    for table in Base.metadata.tables.values():
        for foreign_key in table.foreign_keys:
            if foreign_key.column.table.name == "zones":
                referencing[table.name] = (foreign_key.ondelete or "NO ACTION").upper()
    return referencing


class TestEveryZoneReferenceIsReleased:
    """존을 가리키는 FK 목록과 `delete` 가 내는 문장 목록이 **짝을 이룬다**.

    슬롯 docstring 이 스스로 적어 뒀다 — *"이 해제 목록이 완전한지는 여기 산문으로 지킬 수
    없다. 존을 참조하는 FK 가 또 늘면 그때 이 슬롯이 함께 안 바뀌는 것이 실패 지점이다."*
    이 클래스가 그 자리를 산문 밖에서 붙잡는다: 새 표가 `zones.id` 를 가리키기 시작하면
    `Base.metadata` 쪽 목록이 먼저 늘고, 슬롯이 안 따라오면 여기서 빨개진다. 실제 실패는
    운영에서 *"그 매장의 존 삭제가 무번역 500"* 이라 재현도 로그도 어렵다.

    **`ondelete` 가 그 표의 처리를 정한다** — CASCADE 면 DB 가 지우므로 슬롯에 문장이
    없어야 하고, NO ACTION 이면 슬롯이 자기 문장으로 풀어야 한다. 어느 문장이냐(UPDATE 로
    귀속만 푸느냐, DELETE 로 행째 지우느냐)는 표마다 갈리고 그 근거는 슬롯 docstring 이
    진다 — 여기서 재는 것은 **문장이 있느냐 없느냐**다.
    """

    @staticmethod
    def _delete_statements() -> list[str]:
        factory = _LockHitSessionFactory()
        PostgresZoneRepository(factory).delete(store_id=STORE_ID, zone_id=ZONE_ID)
        return factory.statements

    def test_the_slot_touches_exactly_the_no_action_references(self):
        referencing = _zone_referencing_tables()
        assert referencing, "zones 를 가리키는 FK 가 metadata 에 하나도 없다 — 배럴이 안 읽혔다"

        targets = {
            target
            for target in (_statement_target(statement) for statement in self._delete_statements())
            if target is not None and target != "zones"
        }
        expected = {name for name, ondelete in referencing.items() if ondelete == "NO ACTION"}

        assert targets == expected, (
            f"존 삭제 슬롯이 푸는 표와 NO ACTION 참조가 어긋난다 — "
            f"안 푸는 것 {sorted(expected - targets)}(존 삭제가 FK 로 막혀 무번역 500 이 된다), "
            f"목록에 없는데 만지는 것 {sorted(targets - expected)}"
        )

    def test_cascading_references_get_no_statement(self):
        """CASCADE 인 표에 문장을 내면 DB 가 이미 하는 일을 앱이 한 번 더 한다."""
        cascading = {name for name, ondelete in _zone_referencing_tables().items() if ondelete == "CASCADE"}
        targets = {_statement_target(statement) for statement in self._delete_statements()}
        assert not (cascading & targets), (
            f"CASCADE 참조에 앱이 문장을 내고 있다 — {sorted(cascading & targets)}"
        )

    def test_the_lock_is_the_first_statement_even_when_it_hits(self):
        """행을 물어 뒤 문장이 전부 나가는 이 경로에서도 락이 맨 앞이다."""
        statements = self._delete_statements()
        assert statements[0].startswith("SELECT")
        assert "FOR UPDATE" in statements[0]
        assert statements[-1].startswith("DELETE FROM zones"), (
            "부모 삭제가 마지막이 아니다 — 해제보다 먼저 나가면 그 사이가 FK 로 깨진다"
        )
