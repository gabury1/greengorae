"""RefreshToken R 정본의 **시그니처·발행 SQL** 을 계약으로 재는 래칫.

거울: tests/unit/test_aircon_repository_contract.py · tests/unit/test_hub_repository_contract.py.

여기서 재는 것은 하나다 — **`for_update` 가 포트에만 있고 구현에 안 닿는 상태**를 잡는 것.
CI 에 정적 타입체커가 없어 포트가 그 인자를 받고 어댑터가 무시해도(가지를 지우거나
`.with_for_update()` 를 빠뜨려도) 유닛은 그대로 초록이고, 호출부는 잠갔다고 믿는다. 그래서
반환값이 아니라 **발행되는 문장의 구조**를 본다.

NOTE **이 파일은 "창이 닫힌다"를 재지 않는다.** `FOR UPDATE` 가 나갔다는 것과 그 락이
경쟁을 막았다는 것은 다른 주장이고, 뒤엣것은 실 DB 그물
(`tests/integration/test_postgres_refresh_token_repository_db.py`)의 몫이다. 특히 행이 아직
없는 자리에서는 두 주장이 갈린다 — **0행 락은 아무것도 안 잠근다**(2026-08-06 실 DB 반증).
"""

from __future__ import annotations

import inspect
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy.dialects import postgresql

from app.core.adapters.outbound.persistence.repositories.postgres_refresh_token_repository import (
    PostgresRefreshTokenRepository,
)
from app.core.ports.repositories.refresh_token_repository import RefreshTokenRepository

NOW = datetime(2026, 7, 28, tzinfo=UTC)
TOKEN_ID = UUID("018ff6f2-7b4a-7000-8d84-54c93f5b8a71")
MEMBER_ID = UUID("018ff6f2-7b4a-7000-8d84-54c93f5b8a67")


def _token_row() -> dict[str, Any]:
    """`select(refresh_tokens).mappings()` 가 돌려주는 행 흉내 — 저장 컬럼 전부를 채운다.

    엔티티 복원이 저장값 그대로라 컬럼 하나가 빠지면 그 자리에서 터진다(대역이 조용히
    좁아지지 않는다).
    """
    return {
        "id": TOKEN_ID,
        "member_id": MEMBER_ID,
        "expires_at": NOW + timedelta(days=60),
        "revoked_at": None,
        "created_at": NOW,
    }


class _Result:
    def __init__(self, row):
        self.row = row

    def mappings(self):
        return self

    def one_or_none(self):
        return self.row


class _RecordingSession:
    """발행된 statement 를 순서대로 모으고, 미리 정한 행을 돌려주는 Session 대역."""

    def __init__(self, row):
        self.row = row
        self.statements: list[Any] = []

    def execute(self, statement, params=None):
        self.statements.append(statement)
        return _Result(self.row)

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
    return str(statement.compile(dialect=postgresql.dialect())).lower()


def _find_sql(**kwargs) -> str:
    session = _RecordingSession(_token_row())
    repo = PostgresRefreshTokenRepository(_SessionFactory(session))

    repo.find(TOKEN_ID, **kwargs)

    assert len(session.statements) == 1, "R 은 문장 하나다"
    return _sql(session.statements[0])


class TestForUpdateIsPartOfTheReadContract:
    """R 정본이 **락 여부를 인자로 받는다** — 그 인자가 계약 표면에 있는지부터 잰다."""

    @pytest.mark.parametrize("owner", [RefreshTokenRepository, PostgresRefreshTokenRepository])
    def test_find_accepts_for_update(self, owner):
        assert "for_update" in inspect.signature(owner.find).parameters, (
            "R 정본은 락 여부를 인자로 받는다 — 없으면 호출부가 잠글 방법이 저장소 밖에 없다"
        )

    @pytest.mark.parametrize("owner", [RefreshTokenRepository, PostgresRefreshTokenRepository])
    def test_for_update_is_keyword_only_and_defaults_to_not_locking(self, owner):
        param = inspect.signature(owner.find).parameters["for_update"]
        assert param.kind is inspect.Parameter.KEYWORD_ONLY, (
            "위치인자로 두면 `find(id, True)` 가 되어 호출부에서 무엇이 켜졌는지 안 보인다"
        )
        assert param.default is False, "기본값이 True 가 되면 읽고 끝낼 자리까지 커밋까지 행을 잠근다"

    def test_the_port_and_the_adapter_agree_on_the_read_signature(self):
        """구조적 타이핑이라 어긋나도 isinstance 는 통과한다 — 여기서 맞댄다."""
        port = inspect.signature(RefreshTokenRepository.find)
        adapter = inspect.signature(PostgresRefreshTokenRepository.find)
        assert list(port.parameters) == list(adapter.parameters)


class TestForUpdateActuallyReachesTheStatement:
    """포트가 인자를 받고 구현이 무시하는 상태 — 반환값만 재면 안 잡힌다."""

    def test_locking_read_emits_for_update(self):
        assert "for update" in _find_sql(for_update=True), (
            "`for_update=True` 인데 잠그는 절이 안 나갔다 — 호출부는 잠갔다고 믿는다"
        )

    def test_the_default_read_does_not_lock(self):
        assert "for update" not in _find_sql(), "R 의 기본값은 잠그지 않는 것이다"

    def test_locking_does_not_smuggle_in_a_revoked_predicate(self):
        """폐기된 토큰도 그대로 돌려주는 것이 `find` 의 계약이다(재사용 탐지가 매달려 있다)."""
        assert "revoked_at is null" not in _find_sql(for_update=True)


class TestTheListSlotHasNoLockAxis:
    """`find_all` 에는 `for_update` 를 안 판다 — 열면 0행 락을 잠갔다고 읽게 된다.

    활성 필터 조합의 결과는 0 아니면 1인데, 0행일 때 `SELECT … FOR UPDATE` 는 아무것도
    잠그지 않는다(2026-08-06 실 DB 반증: 없는 키를 잠근 A 옆에서 B 의 같은 키 INSERT 가
    0.00s 로 통과했다. 대조군은 5초 대기). 1행일 때는 뒤따르는 U 가 자기 락 술어로 그 행을
    다시 잡는다. 그래서 이 축은 살 자리가 없다.
    """

    @pytest.mark.parametrize("owner", [RefreshTokenRepository, PostgresRefreshTokenRepository])
    def test_find_all_does_not_open_a_lock_axis(self, owner):
        assert "for_update" not in inspect.signature(owner.find_all).parameters

    def test_calling_find_all_with_a_lock_axis_is_a_runtime_error(self):
        repo = PostgresRefreshTokenRepository(_SessionFactory(_RecordingSession(None)))
        with pytest.raises(TypeError):
            repo.find_all(member_id=uuid4(), for_update=True)
