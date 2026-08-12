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
from app.core.ports.repositories.membership_repository import MembershipRepository


# ---------------------------------------------------------------------------
# 발행 SQL 을 기록하는 대역
# ---------------------------------------------------------------------------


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
    repo = PostgresMembershipRepository(_SessionFactory(session))
    repo.find_by(member_id=uuid4(), store_id=uuid4(), for_update=for_update)
    assert len(session.statements) == 1, (
        f"`find_by` 가 한 문장이 아니다 — 읽기 슬롯에 문장이 늘었다: {len(session.statements)}"
    )
    return _sql(session.statements[0])


class TestForUpdateIsAReadModifierNotAKey:
    """`for_update` 는 **읽는 방식**을 정하는 인자다 — 키 자리에 앉으면 안 된다."""

    @pytest.mark.parametrize("owner", [MembershipRepository, PostgresMembershipRepository])
    def test_for_update_is_keyword_only_with_a_false_default(self, owner):
        """기본값이 `False` 라 호출부 계약이 안 바뀐다 — 그 성질을 여기서 고정한다.

        기본값을 지우면 모든 호출부가 값을 넘겨야 하고, 그 순간 이 인자는 사실상 키
        자리에 앉는다(`tests/unit/test_orm_conventions.py` 의 `_FIND_BY_MODIFIERS` 완화도
        **기본값 있는 bool** 일 때만 적용된다).
        """
        param = inspect.signature(owner.find_by).parameters["for_update"]
        assert param.kind is inspect.Parameter.KEYWORD_ONLY, (
            "위치인자로 두면 `find_by(member_id, store_id, True)` 가 통해 키 순서와 섞인다"
        )
        assert param.default is False, (
            "기본값이 `False` 가 아니면 잠그지 않는 읽기가 조용히 잠그거나, "
            "모든 호출부가 값을 넘겨야 한다"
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
