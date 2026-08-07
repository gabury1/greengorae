"""StoreInvitation 정본 슬롯의 **시그니처·발행 SQL 자체**를 계약으로 재는 래칫.

거울: tests/unit/test_node_repository_contract.py · tests/unit/test_aircon_repository_contract.py.

이 파일이 재는 것은 하나다 — **R 정본이 락 여부를 인자로 받고, 그 인자가 실제 SQL 까지
닿는가.** 포트가 `for_update` 를 받고도 구현이 무시하면(`if for_update:` 가지를 지우거나
`.with_for_update()` 를 빠뜨리면) 호출부는 잠근 줄 알고 계속 돌고, 유닛도 통합도 초록이다:
켜는 호출부가 아직 없으므로 행동 테스트에는 애초에 그 경로가 안 나온다. 그래서 발행되는
문장을 **구조로** 본다.

NOTE **락이 창을 닫는다는 주장은 여기서 하지 않는다.** 이 파일은 "`FOR UPDATE` 가 나가는가"
까지만 재고, 그것으로 무엇이 닫히는지는 포트 docstring 이 슬롯별로 진다 — 매치하는 행이
0개면 그 락은 아무것도 안 잠근다(2026-08-06 실 DB 반증).
"""

from __future__ import annotations

import inspect
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy.dialects import postgresql

from app.core.adapters.outbound.persistence.repositories.postgres_store_invitation_repository import (
    PostgresStoreInvitationRepository,
)
from app.core.domain.models.member.enums.store_role import StoreRole
from app.core.domain.models.member.store_invitation import InviteCodeHash
from app.core.ports.repositories.store_invitation_repository import StoreInvitationRepository


CODE_HASH = InviteCodeHash(value="a" * 64)
NOW = datetime(2026, 8, 7, tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
# 발행 SQL 을 기록하는 대역
# ---------------------------------------------------------------------------


def _invitation_row(**overrides: Any) -> dict[str, Any]:
    """`select(store_invitations).mappings()` 가 돌려주는 행 흉내.

    엔티티 복원이 **저장값 그대로, 엄격하게** 라서 전 필드가 있어야 한다 — 빠지면 SQL 이
    아니라 복원이 먼저 터져 이 파일이 재려던 것을 못 잰다.
    """
    row = {
        "id": uuid4(),
        "store_id": uuid4(),
        "code_hash": CODE_HASH.value,
        "invite_role": StoreRole.OWNER.value,
        "expires_at": NOW + timedelta(days=7),
        "revoked_at": None,
        "used_at": None,
        "created_by_member_id": None,
        "created_at": NOW,
    }
    row.update(overrides)
    return row


class _Result:
    def __init__(self, rows: list[dict[str, Any]]):
        self.rows = rows

    def mappings(self):
        return self

    def all(self):
        return self.rows

    def first(self):
        return self.rows[0] if self.rows else None

    def one_or_none(self):
        return self.rows[0] if self.rows else None


class _RecordingSession:
    """발행된 statement 를 순서대로 모으고, 미리 정한 행을 돌려주는 Session 대역."""

    def __init__(self, script: list[list[dict[str, Any]]]):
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
    def __init__(self, session: _RecordingSession):
        self.session = session

    def __call__(self) -> _RecordingSession:
        return self.session


def _sql(statement) -> str:
    return str(statement.compile(dialect=postgresql.dialect()))


def _find_by_statement(**kwargs: Any) -> str:
    session = _RecordingSession([[_invitation_row()]])
    repo = PostgresStoreInvitationRepository(_SessionFactory(session))
    repo.find_by(code_hash=CODE_HASH, **kwargs)
    assert len(session.statements) == 1, (
        f"`find_by` 가 한 문장이 아니다 — 읽기 슬롯에 문장이 늘면 그 사이가 창이다: "
        f"{[_sql(s) for s in session.statements]}"
    )
    return _sql(session.statements[0])


# ---------------------------------------------------------------------------
# R 정본 — 락 여부는 인자로 받는다
# ---------------------------------------------------------------------------


class TestFindByTakesLockingAsAnArgument:
    """`for_update` 는 키 컬럼이 아니라 **읽는 방식**을 정하는 인자다.

    그 구별을 기계가 알아보게 하는 자리가 두 곳 있다: 유니크 래칫의 명부
    (`tests/unit/test_orm_conventions.py` 의 `_FIND_BY_MODIFIERS`)와 여기다. 명부는
    "기본값 있는 bool 만 키 집합에서 빼 준다"고 정해 두었으므로, 아래 세 단언이 깨지면
    그 완화도 함께 무너진다.
    """

    @pytest.mark.parametrize("owner", [StoreInvitationRepository, PostgresStoreInvitationRepository])
    def test_the_slot_takes_for_update(self, owner):
        assert "for_update" in inspect.signature(owner.find_by).parameters, (
            "R 정본이 락 여부를 인자로 받지 않는다 — 켜고 싶은 호출부가 생기면 "
            "포트를 우회해 어댑터를 직접 부르는 길밖에 없어진다"
        )

    @pytest.mark.parametrize("owner", [StoreInvitationRepository, PostgresStoreInvitationRepository])
    def test_it_is_keyword_only_and_defaults_to_not_locking(self, owner):
        """기본값이 `False` 라서 **호출부 계약이 안 바뀐다** — 그게 이 인자를 열 수 있는 이유다."""
        param = inspect.signature(owner.find_by).parameters["for_update"]
        assert param.kind is inspect.Parameter.KEYWORD_ONLY, (
            "위치인자로 두면 `find_by(code_hash, True)` 가 가능해져 무엇을 켰는지가 안 보인다"
        )
        assert param.default is False, (
            "기본값이 `False` 가 아니면 읽고 끝낼 자리까지 커밋까지 행을 잠근다"
        )

    @pytest.mark.parametrize("owner", [StoreInvitationRepository, PostgresStoreInvitationRepository])
    def test_it_is_annotated_as_a_bool(self, owner):
        """`bool` 이 아니면 "읽는 방식" 이 아니고, 유니크 래칫이 이 이름을 빼 주지 않는다."""
        annotation = inspect.signature(owner.find_by).parameters["for_update"].annotation
        # 모듈이 `from __future__ import annotations` 를 쓰는지에 따라 타입 객체이거나
        # 문자열이다 — 둘 다 받는다(그 차이는 이 계약과 무관하다).
        assert annotation in (bool, "bool"), annotation

    def test_the_key_is_the_hash_and_nothing_else(self):
        """키 축은 `code_hash` 하나다 — 단건 주장의 근거가 `uq_store_invitations_code_hash` 뿐이라서다.

        여기에 축이 하나 더 붙으면 그 조합에 대응하는 UNIQUE 가 없어 `| None` 이 거짓말이
        된다(그 래칫은 `test_orm_conventions.py` 가 스키마와 맞대어 잰다).
        """
        names = [
            name
            for name in inspect.signature(StoreInvitationRepository.find_by).parameters
            if name not in ("self", "for_update")
        ]
        assert names == ["code_hash"], names


class TestTheLockArgumentReachesTheSql:
    """포트가 받은 인자가 **발행되는 문장**까지 닿는가."""

    def test_reading_without_asking_does_not_lock(self):
        """기본 경로는 잠그지 않는다 — 이게 깨지면 조용히 전 읽기가 행을 붙든다."""
        statement = _find_by_statement()
        assert "FOR UPDATE" not in statement, f"안 켰는데 잠근다: {statement}"

    def test_asking_for_the_lock_emits_for_update(self):
        """`for_update=True` 가 `.with_for_update()` 로 배선돼 있는가.

        이 단언이 없으면 배선을 지워도 아무도 안 빨개진다 — 오늘 켜는 호출부가 없어서
        행동 테스트에는 이 경로가 나오지 않는다.
        """
        statement = _find_by_statement(for_update=True)
        assert "FOR UPDATE" in statement, f"켰는데 안 잠근다: {statement}"

    def test_the_lock_does_not_swallow_the_key_predicate(self):
        """락을 얹어도 술어는 그대로다 — 잠그는 문장이 전체 행을 훑으면 안 된다."""
        statement = _find_by_statement(for_update=True)
        assert "store_invitations.code_hash =" in statement, statement

    def test_the_locked_read_still_returns_the_entity(self):
        """락 가지가 반환 경로를 갈라놓지 않았는지 — 두 갈래가 같은 복원을 탄다."""
        session = _RecordingSession([[_invitation_row()]])
        repo = PostgresStoreInvitationRepository(_SessionFactory(session))
        found = repo.find_by(code_hash=CODE_HASH, for_update=True)
        assert found is not None
        assert found.code_hash.value == CODE_HASH.value

    def test_a_missing_row_is_none_even_when_locking(self):
        """매치가 없으면 `None` 이다 — 그리고 그때 그 락은 아무것도 안 잠근다(모듈 docstring)."""
        session = _RecordingSession([[]])
        repo = PostgresStoreInvitationRepository(_SessionFactory(session))
        assert repo.find_by(code_hash=CODE_HASH, for_update=True) is None


class TestTheListSlotHasNoLockAxis:
    """`find_all` 에는 `for_update` 를 안 판다 — 여러 행을 미리 잠그는 요구가 없다.

    잠글 대상이 있는 것은 뒤따르는 `update` 호출 하나마다 그 락 술어(`id`)로 다시 잡는
    한 행뿐이다(포트 docstring 의 NOTE). 이 목록이 미리 다 잠그면 나중 행이 확정되기도
    전에 앞 행들을 커밋까지 묶어 둔다.
    """

    @pytest.mark.parametrize("owner", [StoreInvitationRepository, PostgresStoreInvitationRepository])
    def test_find_all_does_not_open_a_lock_axis(self, owner):
        assert "for_update" not in inspect.signature(owner.find_all).parameters

    def test_calling_find_all_with_a_lock_axis_is_a_runtime_error(self):
        session = _RecordingSession([[]])
        repo = PostgresStoreInvitationRepository(_SessionFactory(session))
        with pytest.raises(TypeError):
            repo.find_all(store_id=uuid4(), for_update=True)


class TestTheUpdateSlotLocksTheRowItRewrites:
    """U 슬롯의 락은 인자가 아니라 **슬롯이 진다** — read-modify-write 가 한 원자라서다."""

    def test_the_locking_select_comes_first_and_carries_for_update(self):
        """(1) 잠그는 SELECT → (4) 통짜 UPDATE. 앞 문장의 `FOR UPDATE` 가 되감기를 막는다.

        이걸 지우면 콜백이 잠기지 않은 값 위에서 판정하고, 통짜 UPDATE 가 그 사이 남이 쓴
        값을 되감는다 — 부분 UPDATE 였다면 안 났을 손실이다(어댑터 (4)의 NOTE).
        """
        session = _RecordingSession([[_invitation_row()], [_invitation_row()]])
        repo = PostgresStoreInvitationRepository(_SessionFactory(session))
        repo.update(uuid4(), lambda invitation: invitation.revoke(now=NOW))

        locking, writing = (_sql(s) for s in session.statements[:2])
        assert locking.startswith("SELECT"), f"첫 문장이 잠그는 SELECT 가 아니다: {locking}"
        assert "FOR UPDATE" in locking, "행을 안 잠근다 — 콜백이 잠기지 않은 값을 본다"
        assert writing.startswith("UPDATE store_invitations"), writing
