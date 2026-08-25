"""Member 정본 슬롯의 **시그니처·발행 SQL 자체**를 계약으로 재는 래칫.

거울: tests/unit/test_node_repository_contract.py · tests/unit/test_hub_repository_contract.py.

Member 에만 있는 항목이 하나 있고 그게 이 파일의 존재 이유다 — **R 정본이 `for_update` 를
받는데, 그 인자가 실제로 `FOR UPDATE` 로 내려가는가**. 실 DB 통합 테스트는 그것을 구별하지
못한다: 켜도 안 켜도 같은 행이 같은 값으로 돌아오고, 락의 효과는 두 세션이 정확히 겹치는
찰나에만 보인다. 그래서 여기서는 발행되는 문장을 **구조로** 본다.

인자가 배선되지 않은 채 포트 시그니처에만 있으면 최악이다 — 호출부가 `for_update=True` 로
"잠갔다"고 믿는데 아무 락도 안 나간다. 그 상태는 락이 아예 없는 것보다 나쁘다.
"""

from __future__ import annotations

import inspect
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy.dialects import postgresql

from app.core.adapters.outbound.persistence.repositories.postgres_member_repository import (
    PostgresMemberRepository,
)
from app.core.ports.repositories.member_repository import MemberRepository
from app.core.domain.services.membership.membership_rules_service import MembershipRulesService


# ---------------------------------------------------------------------------
# 발행 SQL 을 기록하는 대역
# ---------------------------------------------------------------------------


def _member_row() -> dict[str, Any]:
    """`members` 17컬럼 한 행. `Member.model_validate` 가 그대로 받는 모양이다.

    `email` · `phone` 을 `None` 으로 두는 것은 U 의 저장 시점 불변식 ①(이메일이 바뀔 때만
    도는 advisory lock + 중복 검사)을 안 태우기 위해서다 — 이 파일이 재는 것은 락 배선이지
    불변식이 아니다.
    """
    now = datetime(2026, 8, 6, tzinfo=timezone.utc)
    return {
        "id": uuid4(),
        "email": None,
        "name": "Owner",
        "phone": None,
        "birthdate": None,
        "gender": None,
        "region": None,
        "oauth_provider": "google",
        "oauth_subject": "sub-1",
        "is_platform_admin": False,
        "status": "active",
        "withdrawn_at": None,
        "terms_agreed_at": None,
        "privacy_agreed_at": None,
        "marketing_opt_in": False,
        "created_at": now,
        "updated_at": now,
    }


class _Result:
    def __init__(self, rows):
        self.rows = rows

    def mappings(self):
        return self

    def all(self):
        return self.rows

    def first(self):
        return self.rows[0] if self.rows else None

    def one_or_none(self):
        return self.rows[0] if self.rows else None

    def scalars(self):
        return self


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
    session = _RecordingSession([[]])
    repo = PostgresMemberRepository(_SessionFactory(session), MembershipRulesService())

    repo.find(uuid4(), **kwargs)

    assert len(session.statements) == 1, f"R 슬롯이 한 문장이 아니다: {session.statements}"
    return _sql(session.statements[0])


class TestTheReadSlotLocksOnlyWhenAsked:
    """`for_update` 는 배선까지 있어야 계약이다 — 시그니처만 있으면 거짓 안심을 판다."""

    def test_the_default_read_takes_no_lock(self):
        """기본값 `False` 로 읽으면 `FOR UPDATE` 가 안 나간다.

        이 슬롯은 존재 판정·상세 조회처럼 **읽고 끝내는** 자리에서도 불린다. 기본값이
        잠그는 쪽이면 그 호출들이 커밋까지 남의 쓰기를 세운다.
        """
        assert "FOR UPDATE" not in _find_statement()

    def test_asking_for_the_lock_actually_emits_it(self):
        """`for_update=True` 가 `SELECT … FOR UPDATE` 로 내려간다.

        이 배선이 빠지면 인자는 조용히 무시되고, 켠 호출부는 잠갔다고 믿는다.
        """
        statement = _find_statement(for_update=True)

        assert statement.startswith("SELECT"), f"R 슬롯이 SELECT 가 아니다: {statement}"
        assert "FOR UPDATE" in statement, "for_update=True 인데 락이 안 나간다"
        assert "FOR SHARE" not in statement, "고칠 셈으로 읽는 자리라 공유 락으로는 부족하다"

    def test_the_lock_is_scoped_to_the_one_row(self):
        """술어는 PK 하나다 — 단건 보장의 근거가 그것뿐이다(포트 docstring)."""
        statement = _find_statement(for_update=True)

        assert "members.id = " in statement, f"PK 술어가 없다: {statement}"
        assert "store_id" not in statement, "회원은 매장에 매달린 엔티티가 아니다(설계 규칙 4)"


class TestTheUpdateSlotLocksItsOwnRow:
    """R 이 잠갔는지와 무관하게 U 는 자기 락을 건다 — 두 슬롯이 서로에게 기대지 않는다."""

    def test_update_locks_before_it_restores_the_entity(self):
        script = [[_member_row()], [_member_row()]]
        session = _RecordingSession(script)
        repo = PostgresMemberRepository(_SessionFactory(session), MembershipRulesService())

        repo.update(uuid4(), lambda member: None)

        locking = _sql(session.statements[0])
        assert locking.startswith("SELECT"), f"첫 문장이 락 SELECT 가 아니다: {locking}"
        assert "FOR UPDATE" in locking, "U 가 대상 행을 안 잠근다 — 복원한 값이 잠기지 않는다"

    def test_the_write_follows_the_lock_in_the_same_transaction(self):
        script = [[_member_row()], [_member_row()]]
        session = _RecordingSession(script)
        repo = PostgresMemberRepository(_SessionFactory(session), MembershipRulesService())

        repo.update(uuid4(), lambda member: None)

        assert len(session.statements) == 2, f"락 + 통짜 UPDATE 두 문장이 아니다: {session.statements}"
        assert _sql(session.statements[1]).startswith("UPDATE members")


class TestSignaturesEncodeTheContract:
    """CI 에 정적 타입체커가 없다 — 계약을 지키는 것은 런타임 TypeError 다."""

    @pytest.mark.parametrize("owner", [MemberRepository, PostgresMemberRepository])
    def test_for_update_is_keyword_only_and_defaults_to_false(self, owner):
        """기본값이 `False` 라 기존 호출부 계약이 안 바뀐다.

        키워드 전용인 이유: 위치로 받으면 `find(member_id, True)` 가 되어, 읽는 사람이
        그 `True` 가 락인지 다른 무엇인지 이름으로 알 수 없다.
        """
        param = inspect.signature(getattr(owner, "find")).parameters["for_update"]

        assert param.default is False, "기본값이 False 가 아니면 읽고 끝낼 자리까지 잠근다"
        assert param.kind is inspect.Parameter.KEYWORD_ONLY

    @pytest.mark.parametrize("owner", [MemberRepository, PostgresMemberRepository])
    def test_the_read_slot_takes_its_key_positionally(self, owner):
        """`member_id` 는 위치 인자로 남는다 — 오늘의 호출부 셋이 그렇게 부른다."""
        names = [n for n in inspect.signature(getattr(owner, "find")).parameters if n != "self"]

        assert names[0] == "member_id", f"R 슬롯의 첫 인자가 키가 아니다 — {names}"

    def test_passing_the_lock_positionally_is_a_runtime_error(self):
        repo = PostgresMemberRepository(_SessionFactory(_RecordingSession([[]])), MembershipRulesService())

        with pytest.raises(TypeError):
            repo.find(uuid4(), True)


class TestSlotsWithNoOccupantAreNotDeclared:
    """점유자 0인 슬롯은 다음 사람이 집어드는 함정이다 — 선언하지 않는다.

    비운 근거는 슬롯마다 다르고 포트 docstring 이 진다(C 는 운영 생성 경로가 `claim`
    하나, `find_by` 는 그 모양인 점유자가 없음, `find_all` 은 조회 포트, D 는 회원을
    지우지 않음).
    """

    @pytest.mark.parametrize("slot", ["create", "find_by", "find_all", "delete"])
    def test_empty_slot_is_absent(self, slot):
        assert not hasattr(MemberRepository, slot), (
            f"`{slot}` 은 이 포트에서 점유자가 0이다. 완결성을 이유로 만들지 말 것."
        )


class TestAdapterActuallyImplementsEverySlot:
    """Protocol 명시 상속(`class PostgresMemberRepository(MemberRepository)`)의 함정.

    포트에서 이름을 바꾸고 어댑터에서 안 바꾸면 **상속된 `...` 본문이 None 을 조용히
    반환**하며 isinstance 검사도 통과한다. 그래서 "자기 클래스가 직접 정의했나"를 잰다.
    """

    @pytest.mark.parametrize("slot", ["claim", "find", "update"])
    def test_slot_is_defined_by_the_adapter_itself(self, slot):
        assert slot in PostgresMemberRepository.__dict__, (
            f"`{slot}` 이 포트에서 상속만 되고 있다 — 호출하면 None 이 조용히 돌아온다"
        )
