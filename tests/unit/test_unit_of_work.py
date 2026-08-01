"""`UnitOfWork` 경계가 실제로 무엇을 하는지 재는 테스트.

여기서 재는 것은 셋이다:
  1. 블록 안의 저장소가 **자기 세션을 새로 열지 않고 합류**하는가
  2. 정상 종료 = 커밋 · 예외 = 롤백 인가
  3. 중첩이 거절되는가

⚠️ **여기서 안 재는 것**: 진짜 Postgres 에서 두 저장소의 쓰기가 함께 커밋/롤백되는지.
그건 실 DB 통합 테스트 몫이다(`tests/integration/`). 이 파일은 `sessionmaker` 를 대역으로
바꿔 "누가 세션을 열고 누가 커밋하나"만 본다 — 그 배선이 이 판의 핵심이라서다.
"""

from __future__ import annotations

import threading

import pytest

from app.core.adapters.outbound.persistence.sqlalchemy_unit_of_work import SqlAlchemyUnitOfWork
from app.core.adapters.outbound.persistence.write_tx import current_session, write_tx


class FakeSession:
    """`Session` 중 이 경계가 실제로 쓰는 넷만 구현한 대역."""

    def __init__(self, name: str):
        self.name = name
        self.committed = 0
        self.rolled_back = 0
        self.closed = 0

    def commit(self) -> None:
        self.committed += 1

    def rollback(self) -> None:
        self.rolled_back += 1

    def close(self) -> None:
        self.closed += 1

    # `with session_factory() as session:` 형태를 `write_tx` 가 쓴다.
    def __enter__(self) -> "FakeSession":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


class FakeSessionFactory:
    def __init__(self) -> None:
        self.made: list[FakeSession] = []

    def __call__(self) -> FakeSession:
        session = FakeSession(f"s{len(self.made)}")
        self.made.append(session)
        return session


def test_repository_opens_its_own_transaction_when_there_is_no_unit_of_work() -> None:
    """UnitOfWork 밖에서는 전과 똑같다 — 자기 세션을 열고 스스로 커밋한다."""
    factory = FakeSessionFactory()

    with write_tx(factory) as session:  # type: ignore[arg-type]
        assert session is factory.made[0]

    assert len(factory.made) == 1
    assert factory.made[0].committed == 1


def test_repository_joins_the_open_unit_of_work_and_does_not_commit() -> None:
    """블록 안에서는 세션을 새로 열지 않고, 커밋도 블록이 한다.

    이것이 "저장소를 한 줄도 안 고치고 여러 슬롯을 한 트랜잭션으로 묶는다"의 실체다.
    """
    factory = FakeSessionFactory()
    uow = SqlAlchemyUnitOfWork(factory)  # type: ignore[arg-type]

    with uow:
        uow_session = factory.made[0]
        with write_tx(factory) as first:  # type: ignore[arg-type]
            assert first is uow_session
        with write_tx(factory) as second:  # type: ignore[arg-type]
            assert second is uow_session
        # 두 번 들어갔다 나왔는데도 아직 아무도 커밋하지 않았다.
        assert uow_session.committed == 0
        assert len(factory.made) == 1

    assert uow_session.committed == 1
    assert uow_session.closed == 1


def test_unit_of_work_rolls_back_on_exception_and_does_not_swallow_it() -> None:
    factory = FakeSessionFactory()
    uow = SqlAlchemyUnitOfWork(factory)  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="boom"):
        with uow:
            with write_tx(factory):  # type: ignore[arg-type]
                pass
            raise ValueError("boom")

    session = factory.made[0]
    assert session.committed == 0
    assert session.rolled_back == 1
    assert session.closed == 1


def test_a_failure_inside_the_block_does_not_leave_a_half_written_transaction() -> None:
    """합류한 구간에서 예외가 나도 롤백은 바깥이 한다 — 중간까지 쓴 것이 안 남는다."""
    factory = FakeSessionFactory()
    uow = SqlAlchemyUnitOfWork(factory)  # type: ignore[arg-type]

    with pytest.raises(ValueError):
        with uow:
            with write_tx(factory):  # type: ignore[arg-type]
                raise ValueError("저장소 안에서 터졌다")

    session = factory.made[0]
    assert session.committed == 0
    assert session.rolled_back == 1


def test_nesting_is_refused() -> None:
    """중첩을 허용하면 안쪽이 조용히 no-op 이 되고, 커밋 지점이 안 읽힌다."""
    factory = FakeSessionFactory()
    uow = SqlAlchemyUnitOfWork(factory)  # type: ignore[arg-type]

    with uow:
        with pytest.raises(RuntimeError, match="중첩"):
            with SqlAlchemyUnitOfWork(factory):  # type: ignore[arg-type]
                pass


def test_the_ambient_marker_is_restored_even_when_the_block_raises() -> None:
    """세운 사람이 지운다 — 예외로 빠져나가도 다음 요청에 흔적이 안 남는다."""
    factory = FakeSessionFactory()
    assert current_session() is None

    with pytest.raises(ValueError):
        with SqlAlchemyUnitOfWork(factory):  # type: ignore[arg-type]
            assert current_session() is not None
            raise ValueError

    assert current_session() is None


def test_one_thread_does_not_see_another_threads_transaction() -> None:
    """`ContextVar` 라 스레드마다 갈린다.

    FastAPI 는 동기 라우트를 스레드풀로 돌린다 — 여기가 새면 한 요청의 쓰기가 다른 요청의
    트랜잭션에 얹힌다. 그래서 인스턴스를 공유해도 안전하다는 주장의 근거가 이 테스트다.
    """
    factory = FakeSessionFactory()
    seen: list[object] = []

    def worker() -> None:
        seen.append(current_session())

    with SqlAlchemyUnitOfWork(factory):  # type: ignore[arg-type]
        thread = threading.Thread(target=worker)
        thread.start()
        thread.join()

    assert seen == [None]
