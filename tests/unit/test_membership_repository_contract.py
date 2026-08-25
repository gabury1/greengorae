"""Membership 정본 슬롯의 **시그니처·발행 SQL** 을 계약으로 재는 래칫.

거울: tests/unit/test_hub_repository_contract.py · tests/unit/test_node_repository_contract.py.

Membership 에만 있는 항목은 `find_by` 의 `for_update` 다. CI 에 정적 타입체커가 없어
(dev 의존성 = pytest·pytest-asyncio·import-linter·ruff) 인자 하나가 포트에만 있고 구현엔
없어도 아무도 안 잡는다. 그리고 구현에 있어도 `if for_update:` 가지나
`.with_for_update()` 를 빠뜨리면 **호출부는 잠근 줄 알고 락은 안 나간다** — 대역을 재는
유닛 테스트는 그 갈림을 못 본다. 그래서 여기서는 발행되는 문장을 직접 컴파일해 본다.

NOTE 이 파일은 "`for_update=True` 면 `FOR UPDATE` 가 나간다"까지만 잰다. **그 락이 무슨
창을 닫는가는 여기 없다** — 0행을 매치한 `SELECT … FOR UPDATE` 는 아무것도 잠그지 않으므로
(2026-08-06 실 DB 반증) 신규 삽입 경합은 이것으로 안 닫힌다. 근거는 포트 docstring 이다.

저장 시점 게이트의 **자리**(락과 쓰기 사이)도 여기서 잰다 — `MembershipRulesService` 가
포트를 안 드는 근거가 그 자리이기 때문이다. 그 서비스가 스스로 읽으면 읽기가 이 트랜잭션
밖으로 나가는데, 문장 순서를 재지 않으면 그 이동이 조용히 통과한다.
"""

from __future__ import annotations

import inspect
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy.dialects import postgresql

from app.core.adapters.outbound.persistence.repositories.postgres_membership_repository import (
    PostgresMembershipRepository,
)
from app.core.domain.models.member.enums.store_role import StoreRole
from app.core.domain.models.member.membership import Membership
from app.core.ports.repositories.membership_repository import MembershipRepository
from app.core.domain.services.membership.membership_rules_service import MembershipRulesService


# ---------------------------------------------------------------------------
# 발행 SQL 을 기록하는 대역
# ---------------------------------------------------------------------------


_NOW = datetime(2026, 8, 25, 12, 0, tzinfo=timezone.utc)


def _membership_row() -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    return {
        "id": uuid4(),
        "member_id": uuid4(),
        "store_id": uuid4(),
        "store_role": "staff",
        "status": "active",
        "created_at": now,
        "updated_at": now,
    }


def _membership_entity() -> Membership:
    return Membership.model_validate(_membership_row())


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


def _find_by_statement(*, for_update: bool) -> str:
    session = _RecordingSession([[_membership_row()]])
    repo = PostgresMembershipRepository(_SessionFactory(session), MembershipRulesService())
    repo.find_by(member_id=uuid4(), store_id=uuid4(), for_update=for_update)
    assert len(session.statements) == 1, (
        f"`find_by` 가 한 문장이 아니다 — 읽기 슬롯에 문장이 늘었다: {len(session.statements)}"
    )
    return _sql(session.statements[0])


class TestForUpdateIsAReadModifierNotAKey:
    """`for_update` 는 **읽는 방식**을 정하는 인자다 — 키 자리에 저장되면 안 된다."""

    @pytest.mark.parametrize("owner", [MembershipRepository, PostgresMembershipRepository])
    def test_for_update_is_keyword_only_with_a_false_default(self, owner):
        """기본값이 `False` 라 호출부 계약이 안 바뀐다 — 그 성질을 여기서 고정한다.

        기본값을 지우면 모든 호출부가 값을 넘겨야 하고, 그 순간 이 인자는 사실상 키
        자리에 저장된다(`tests/unit/test_orm_conventions.py` 의 `_FIND_BY_MODIFIERS` 완화도
        **기본값 있는 bool** 일 때만 적용된다).
        """
        param = inspect.signature(owner.find_by).parameters["for_update"]
        assert param.kind is inspect.Parameter.KEYWORD_ONLY, (
            "위치인자로 두면 `find_by(member_id, store_id, True)` 가 통해 키 순서와 섞인다"
        )
        assert param.default is False, (
            "기본값이 `False` 가 아니면 잠그지 않는 읽기가 조용히 잠그거나, 모든 호출부가 값을 넘겨야 한다"
        )

    def test_the_port_and_the_adapter_take_the_same_keys(self):
        """구조적 타이핑이라 시그니처가 갈려도 런타임까지 안 잡힌다."""
        port = list(inspect.signature(MembershipRepository.find_by).parameters)
        adapter = list(inspect.signature(PostgresMembershipRepository.find_by).parameters)
        assert port == adapter, f"포트와 구현의 `find_by` 인자가 갈렸다: {port} vs {adapter}"


class TestTheLockActuallyReachesTheStatement:
    """포트가 인자를 받고도 구현이 무시하면 호출부만 잠근 줄 안다."""

    def test_for_update_true_emits_a_locking_select(self):
        statement = _find_by_statement(for_update=True)
        assert statement.lstrip().upper().startswith("SELECT"), statement
        assert "FOR UPDATE" in statement.upper(), (
            "`for_update=True` 인데 `FOR UPDATE` 가 안 나갔다 — "
            f"`if for_update:` 가지나 `.with_for_update()` 가 빠졌다:\n{statement}"
        )

    def test_for_update_false_does_not_lock(self):
        """기본 갈래가 잠그면 읽고 끝낼 자리가 커밋까지 남의 행을 쥔다."""
        statement = _find_by_statement(for_update=False)
        assert "FOR UPDATE" not in statement.upper(), (
            f"기본값이 잠그고 있다 — 읽기 전용 호출부가 락을 끌고 다닌다:\n{statement}"
        )

    def test_the_natural_key_stays_in_the_predicate(self):
        """락 여부와 무관하게 술어는 `(member_id, store_id)` 둘이다.

        한쪽이 빠지면 `.one_or_none()` 이 다건을 만나 터지거나, 남의 소속을 돌려준다.
        """
        for for_update in (False, True):
            statement = _find_by_statement(for_update=for_update)
            assert "memberships.member_id" in statement, statement
            assert "memberships.store_id" in statement, statement


class TestAdapterActuallyImplementsEverySlot:
    """포트에서 이름을 바꾸고 구현에서 안 바꾸면 상속된 `...` 본문이 None 을 조용히 반환한다."""

    @pytest.mark.parametrize("slot", ["create", "find_by", "update"])
    def test_slot_is_defined_by_the_adapter_itself(self, slot):
        assert slot in PostgresMembershipRepository.__dict__, (
            f"`{slot}` 이 포트에서 상속만 되고 있다 — 호출하면 None 이 조용히 돌아온다"
        )


class TestSlotsWithNoOccupantAreNotDeclared:
    """점유자 0인 슬롯은 다음 사람이 집어드는 함정이다 — 선언하지 않는다(포트 docstring)."""

    @pytest.mark.parametrize("slot", ["find", "find_all", "delete"])
    def test_empty_slot_is_absent(self, slot):
        assert not hasattr(MembershipRepository, slot), (
            f"`{slot}` 은 점유자가 0이다. 소속은 지우지 않고(보관이 전이다), "
            "식별자 조회·목록은 `MembershipQueries` 가 진다."
        )


# ---------------------------------------------------------------------------
# 저장 시점 게이트의 자리 — 락 안에서 판정한다
# ---------------------------------------------------------------------------


def _member_gate_row() -> dict[str, Any]:
    return {"status": "active", "withdrawn_at": None}


class TestTheSaveTimeGateJudgesInsideTheLock:
    """판정의 재료는 **이 트랜잭션이 잠근 채 읽은 값**이다 — 그래서 서비스가 포트를 안 든다.

    `MembershipRulesService` 가 포트를 들어 스스로 읽으면 그 읽기가 여기서 연 트랜잭션
    밖으로 나가고, 잠근 값과 판정한 값이 갈린다. 재는 것은 발행 순서와 락 여부뿐이다 —
    무슨 창이 닫히는가는 위 NOTE 대로 여기 없다.
    """

    def test_the_create_gate_locks_both_parent_rows_before_the_insert(self):
        session = _RecordingSession(
            [
                [_member_gate_row()],
                [{"status": "ACTIVE"}],
                [],
                [_membership_row()],
            ]
        )
        repo = PostgresMembershipRepository(_SessionFactory(session), MembershipRulesService())

        repo.create(_membership_entity())

        kinds = [_sql(statement) for statement in session.statements]
        assert len(kinds) == 4, f"게이트 둘 + INSERT + 되읽기 네 문장이 아니다: {kinds}"
        assert "FOR UPDATE" in kinds[0].upper(), f"회원 행을 안 잠그고 판정한다:\n{kinds[0]}"
        assert "FOR UPDATE" in kinds[1].upper(), f"매장 행을 안 잠그고 판정한다:\n{kinds[1]}"
        assert kinds[2].upper().startswith("INSERT"), (
            f"게이트가 INSERT 앞에 없다 — 판정이 쓰기 뒤로 밀렸다: {kinds[2]}"
        )

    def test_the_last_owner_count_sits_between_the_lock_and_the_update(self):
        owner_row = _membership_row() | {"store_role": "owner"}
        session = _RecordingSession([[owner_row], [], [owner_row | {"store_role": "staff"}]])
        repo = PostgresMembershipRepository(_SessionFactory(session), MembershipRulesService())

        repo.update(
            member_id=owner_row["member_id"],
            membership_id=owner_row["id"],
            mutate=lambda membership: membership.change_role(StoreRole.STAFF, now=_NOW),
        )

        kinds = [_sql(statement) for statement in session.statements]
        assert len(kinds) == 3, f"락 + 세기 + 통짜 UPDATE 세 문장이 아니다: {kinds}"
        assert "FOR UPDATE" in kinds[0].upper(), f"대상 행을 안 잠그고 시작한다:\n{kinds[0]}"
        assert kinds[1].upper().startswith("SELECT"), (
            f"남은 owner 를 세는 문장이 락과 UPDATE 사이에 없다: {kinds[1]}"
        )
        assert kinds[2].upper().startswith("UPDATE"), f"판정 뒤가 통짜 UPDATE 가 아니다: {kinds[2]}"
