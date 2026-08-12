"""`write_tx()` 커밋 계약 — 쓰기 35곳이 공유하는 9줄을 여기서 고정한다.

`write_tx()`(persistence/write_tx.py)는 `session_factory()`가 여는 `Session`을
`engine.begin()`과 같은 커밋 의미로 맞추는 유일한 지점이다 — 이 파일이 잠그는 계약이
무너지면 쓰기 경로 전체가 조용히 롤백되거나 반대로 실패해도 커밋될 수 있다. 진짜
`Session`/DB 없이 `__enter__`/`__exit__`/`commit()` 프로토콜만 흉내 내는 `FakeSession`으로
충분하다 — 검증 대상은 SQL이 아니라 `with`/예외/제너레이터 종료 시점의 커밋 여부다.

6경로:
    1. 정상 종료 → commit 호출.
    2. 블록 안 `Exception` → commit 미호출(예외는 그대로 전파).
    3. 블록 안 `BaseException`(Exception이 아닌 계열) → 마찬가지로 commit 미호출.
    4. `with`로 진입하지 않고 버려진 제너레이터 → session_factory 자체가 안 불린다
       (`with`를 빠뜨려도 절반짜리 부작용이 없다).
    5. 블록 안 `return`(호출자 함수 조기 반환) → 예외가 아니므로 commit 호출.
    6. 블록 안 `break`(호출자 루프 탈출) → 예외가 아니므로 commit 호출.
"""

from __future__ import annotations

import pytest

from app.core.adapters.outbound.persistence.write_tx import write_tx


class FakeSession:
    """`Session`의 `with`/`commit()` 프로토콜만 흉내 낸다(DB 없음)."""

    def __init__(self) -> None:
        self.committed = False
        self.rolled_back = False
        self.closed = False
        self.exc_type: type[BaseException] | None = None
        # 실물 `Session.info` — 경계가 깊이와 rollback-only 딱지를 여기 둔다.
        self.info: dict[str, object] = {}

    def __enter__(self) -> "FakeSession":
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        self.closed = True
        self.exc_type = exc_type
        return False  # 예외를 삼키지 않는다 — 실제 Session과 동일.

    def commit(self) -> None:
        self.committed = True

    def rollback(self) -> None:
        self.rolled_back = True


class FakeSessionFactory:
    """`sessionmaker(engine)`처럼 호출될 때마다(여기선 항상 같은) `Session`을 내준다."""

    def __init__(self) -> None:
        self.session = FakeSession()
        self.call_count = 0

    def __call__(self) -> FakeSession:
        self.call_count += 1
        return self.session


def test_write_tx_commits_on_normal_exit():
    factory = FakeSessionFactory()

    with write_tx(factory) as session:
        assert session is factory.session

    assert factory.session.committed is True
    assert factory.session.closed is True


def test_write_tx_does_not_commit_on_exception():
    factory = FakeSessionFactory()

    with pytest.raises(ValueError):
        with write_tx(factory) as session:
            assert session is factory.session
            raise ValueError("boom")

    assert factory.session.committed is False
    assert factory.session.closed is True
    assert factory.session.exc_type is ValueError


def test_write_tx_does_not_commit_on_base_exception():
    """`Exception`이 아닌 `BaseException` 계열(예: 강제 취소성 예외)도 커밋을 막는다 —
    `write_tx`가 `except Exception`처럼 좁혀 잡지 않고 아무것도 잡지 않기 때문이다."""

    class Cancelled(BaseException):
        pass

    factory = FakeSessionFactory()

    with pytest.raises(Cancelled):
        with write_tx(factory) as session:
            assert session is factory.session
            raise Cancelled()

    assert factory.session.committed is False
    assert factory.session.exc_type is Cancelled


def test_write_tx_discarded_without_entering_never_touches_session_factory():
    """`with`로 진입하지 않은 제너레이터는 아무 부작용도 없다 — session_factory 자체가 안 불린다."""
    factory = FakeSessionFactory()

    _unused = write_tx(factory)
    del _unused

    assert factory.call_count == 0


def test_write_tx_commits_on_early_return():
    factory = FakeSessionFactory()

    def do_write() -> str:
        with write_tx(factory) as session:
            session.commit  # 속성 접근만 — 실제 커밋은 write_tx 종료 시 한 번만 일어나야 한다.
            return "early"
        return "unreached"  # pragma: no cover

    assert do_write() == "early"
    assert factory.session.committed is True


def test_write_tx_commits_on_break():
    factory = FakeSessionFactory()

    for _ in range(3):
        with write_tx(factory) as session:
            assert session is factory.session
            break

    assert factory.session.committed is True
    assert factory.call_count == 1
