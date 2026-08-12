"""`UnitOfWork` 경계가 실제로 무엇을 하는지 재는 테스트.

여기서 재는 것은 넷이다:
  1. 블록 안의 저장소가 **자기 세션을 새로 열지 않고 합류**하는가
  2. 정상 종료 = 커밋 · 예외 = 롤백 인가
  3. 중첩이 합류하는가 — `UnitOfWork` 끼리도, `write_tx` 끼리도
  4. 안쪽 실패를 호출자가 **삼켜도** 최상위가 커밋을 거부하는가(rollback-only 딱지)

NOTE **여기서 안 재는 것**: 진짜 Postgres 에서 두 저장소의 쓰기가 함께 커밋/롤백되는지.
그건 실 DB 통합 테스트 몫이다(`tests/integration/`). 이 파일은 `sessionmaker` 를 대역으로
바꿔 "누가 세션을 열고 누가 커밋하나"만 본다 — 그 배선이 이 판의 핵심이라서다.
"""

from __future__ import annotations

import threading

import pytest

from app.core.adapters.outbound.persistence.sqlalchemy_unit_of_work import SqlAlchemyUnitOfWork
from app.core.adapters.outbound.persistence.write_tx import (
    TransactionRolledBack,
    current_session,
    write_tx,
)


class FakeSession:
    """`Session` 중 이 경계가 실제로 쓰는 넷만 구현한 대역."""

    def __init__(self, name: str):
        self.name = name
        self.committed = 0
        self.rolled_back = 0
        self.closed = 0
        # 실물 `Session.info` 와 같은 자리 — 깊이와 rollback-only 딱지가 여기 산다.
        # 경계가 상태를 **세션에** 두는 것이 이 설계의 요점이라 대역도 갖춰야 한다.
        self.info: dict[str, object] = {}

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


def test_nesting_joins_the_outermost_boundary() -> None:
    """중첩은 **합류**다 — 안쪽은 세션을 새로 열지도, 커밋하지도 않는다.

    부르는 쪽이 자기가 중첩인지 알 필요가 없어야 한다는 것이 이 계약의 요점이다. 그래야
    경계를 여는 함수를 다른 경계 안에서 재사용할 수 있다(`hub_service.unregister` 가 그
    모양이다). 안쪽이 조용히 no-op 이 되는 대가는 아래 rollback-only 딱지가 갚는다.
    """
    factory = FakeSessionFactory()
    uow = SqlAlchemyUnitOfWork(factory)  # type: ignore[arg-type]

    with uow:
        outer_session = factory.made[0]
        with SqlAlchemyUnitOfWork(factory):  # type: ignore[arg-type]
            assert current_session() is outer_session
            assert len(factory.made) == 1, "안쪽이 세션을 새로 열었다"
        assert outer_session.committed == 0, "안쪽이 커밋했다 — 커밋은 최상위 몫이다"

    assert outer_session.committed == 1
    assert outer_session.closed == 1


def test_nested_write_tx_joins_and_only_the_outermost_commits() -> None:
    """`write_tx` 도 자기 밑으로 경계를 전파한다 — 저장소 조립이 원자가 되는 근거다.

    전에는 `write_tx` 가 `_ambient_session` 을 읽기만 하고 자기가 만든 세션은 올리지 않아,
    `with write_tx(...)` 로 감싼 저장소 조립이 런타임에 아무 효과가 없었다(안쪽 슬롯들이
    각자 커밋했다).
    """
    factory = FakeSessionFactory()

    with write_tx(factory) as outer:  # type: ignore[arg-type]
        with write_tx(factory) as inner:  # type: ignore[arg-type]
            assert inner is outer
        assert outer.committed == 0, "안쪽 write_tx 가 커밋했다"

    assert len(factory.made) == 1
    assert factory.made[0].committed == 1


def test_a_swallowed_failure_inside_a_nested_boundary_refuses_the_commit() -> None:
    """안쪽 실패를 호출자가 삼켜도 최상위는 커밋하지 않는다 — 딱지가 두 번째 통로다.

    **이것이 중첩을 허용하면서 안전을 유지하는 장치다.** 안쪽 블록은 롤백을 실행할 권한이
    없다(자기 세션이 아니다). 그래서 실패 사실이 위로 전달되는 통로가 예외 하나뿐인데,
    호출자가 `except` 로 삼키면 그 통로가 막히고 최상위는 "잘 끝났다"로 읽어 커밋한다.
    딱지는 예외와 **별개로** 세션에 남아 그 커밋을 막는다.
    """
    factory = FakeSessionFactory()
    uow = SqlAlchemyUnitOfWork(factory)  # type: ignore[arg-type]

    with pytest.raises(TransactionRolledBack):
        with uow:
            try:
                with SqlAlchemyUnitOfWork(factory):  # type: ignore[arg-type]
                    raise ValueError("안쪽이 죽었다")
            except ValueError:
                pass  # 호출자가 삼킨다 — 예외 통로가 여기서 끊긴다

    session = factory.made[0]
    assert session.committed == 0, "안쪽이 죽었는데 최상위가 커밋했다"
    assert session.rolled_back == 1
    assert session.closed == 1


def test_a_swallowed_failure_inside_a_nested_write_tx_also_refuses_the_commit() -> None:
    """딱지는 `write_tx` 에도 같은 규칙으로 붙는다 — 두 부품의 계약이 갈리면 안 된다."""
    factory = FakeSessionFactory()

    with pytest.raises(TransactionRolledBack):
        with write_tx(factory):  # type: ignore[arg-type]
            try:
                with write_tx(factory):  # type: ignore[arg-type]
                    raise ValueError("안쪽이 죽었다")
            except ValueError:
                pass

    assert factory.made[0].committed == 0
    assert factory.made[0].rolled_back == 1


def test_the_ambient_marker_is_restored_even_when_the_block_raises() -> None:
    """세운 사람이 지운다 — 예외로 빠져나가도 다음 요청에 흔적이 안 남는다."""
    factory = FakeSessionFactory()
    assert current_session() is None

    with pytest.raises(ValueError):
        with SqlAlchemyUnitOfWork(factory):  # type: ignore[arg-type]
            assert current_session() is not None
            raise ValueError

    assert current_session() is None


def test_two_threads_sharing_one_instance_do_not_clobber_each_others_session() -> None:
    """**같은 인스턴스**를 두 흐름이 겹쳐 써도 각자 자기 세션을 커밋·닫는다.

    WHY 이 그물이 있는가(2026-08-02): 구현이 `self._session`/`self._token` 을 인스턴스에
    달고 있었고, docstring 은 "상태는 ContextVar 에 있으므로 공유해도 안전하다"고
    적고 있었다. 컨테이너가 인스턴스를 하나만 만들므로 두 요청이 겹치면 나중 것이
    `_session` 을 덮어써서, 앞 요청의 `__exit__` 가 **남의 세션을 커밋하고 자기 것은
    열린 채 버린다**. 실 DB 에서는 그 버려진 세션이 쥔 행 잠금이 남아 뒤따르는
    트랜잭션이 영영 대기했다(작업서 동시 완료/취소).

    위 `test_one_thread_does_not_see_another_threads_transaction` 은 이걸 못 잡는다 —
    그쪽은 **블록을 하나만** 열고 다른 스레드가 그것을 보는지만 본다. 겹쳐 열어야 한다.
    """
    factory = FakeSessionFactory()
    uow = SqlAlchemyUnitOfWork(factory)  # type: ignore[arg-type]
    inner_open = threading.Event()
    outer_may_exit = threading.Event()
    seen: dict[str, object] = {}

    def worker() -> None:
        with uow:
            seen["inner"] = current_session()
            inner_open.set()
            outer_may_exit.wait(timeout=5)

    thread = threading.Thread(target=worker)
    with uow:
        seen["outer"] = current_session()
        thread.start()
        assert inner_open.wait(timeout=5)
        # 다른 흐름이 블록을 연 뒤에도 내 세션은 그대로다.
        assert current_session() is seen["outer"]
    outer_may_exit.set()
    thread.join(timeout=5)

    assert seen["outer"] is not seen["inner"]
    assert len(factory.made) == 2
    # 둘 다 자기 것을 정확히 한 번씩 커밋하고 닫았다 — 남의 것을 두 번 커밋하지 않았다.
    for session in factory.made:
        assert (session.committed, session.rolled_back, session.closed) == (1, 0, 1)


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
