"""중첩 트랜잭션 경계의 실 DB 회귀.

**왜 대역 테스트만으로는 부족한가.** `tests/unit/test_unit_of_work.py` 는 `sessionmaker` 를
대역으로 바꿔 "누가 세션을 열고 누가 커밋하나"를 센다 — 배선은 그것으로 충분히 재진다.
그러나 이 판의 주장은 배선이 아니라 **데이터**다: *"안쪽이 실패하면 바깥이 쓴 행도 남지
않는다."* 대역은 `commit()` 호출 횟수만 세므로 그 문장을 원리적으로 못 잰다. 커밋을 안 불렀는데
행이 남는 경로(자기 세션을 따로 열어 먼저 커밋해 버리는 것)가 정확히 이번에 고친 버그였다.

여기서 재는 것 셋:
  · 중첩이 **같은 세션**에 합류하고, 커밋이 최상위에서 한 번만 일어나는가
  · 안쪽 실패를 호출자가 **삼켜도** 최상위가 커밋을 거부하고 전부 되감는가
  · 경계를 빠져나온 뒤 `_ambient_session` 이 깨끗한가 (다음 요청에 흔적이 안 남는다)

쓰기 주체로 `PostgresRefreshTokenRepository` 를 쓴다 — 한 문장으로 끝나는 INSERT 라 경계
말고 다른 것이 실패에 끼어들지 않는다. 이 파일은 그 저장소의 계약을 재지 않는다(그건
`test_postgres_refresh_token_repository_db.py` 몫이다).

로컬 Postgres(compose)가 떠 있을 때만 실행 — 없으면 skip.
가드 계약(스킵/실패 조건)은 `tests/integration/conftest.py` 한 곳에 있다.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.core.adapters.outbound.persistence.repositories.postgres_refresh_token_repository import (
    PostgresRefreshTokenRepository,
)
from app.core.adapters.outbound.persistence.sqlalchemy_unit_of_work import SqlAlchemyUnitOfWork
from app.core.adapters.outbound.persistence.write_tx import (
    TransactionRolledBack,
    current_session,
    write_tx,
)
from app.core.domain.models.auth.refresh_token import RefreshToken

from tests.integration.conftest import DB_URL, make_integration_engine

# 이 파일 전용 식별자 — 형제 통합 테스트와 겹치면 `_cleanup()` 이 서로의 행을 지운다
# (conftest 의 DB_URL 주석이 그 자리를 설명한다).
MEMBER_ID = UUID("019710aa-0000-7000-8000-0000000000c1")
# 회원이 둘인 이유: `uq_refresh_tokens_active_member` 가 **회원당 활성 토큰 하나**만
# 허용한다. 바깥과 안쪽이 각각 한 행씩 써야 "바깥이 쓴 것도 함께 사라진다"를 잴 수 있어서,
# 두 행을 서로 다른 회원에 둔다 — 같은 회원에 두면 그 인덱스가 먼저 터져 경계가 아니라
# 제약을 재게 된다.
OTHER_MEMBER_ID = UUID("019710aa-0000-7000-8000-0000000000c2")
TOKEN_A = UUID("6f1d3a10-0000-4000-8000-0000000000c1")
TOKEN_B = UUID("6f1d3a10-0000-4000-8000-0000000000c2")

TTL = timedelta(days=60)


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


@pytest.fixture()
def engine():
    engine = make_integration_engine(DB_URL)
    _cleanup(engine)
    _seed_member(engine)
    yield engine
    _cleanup(engine)
    engine.dispose()


@pytest.fixture()
def factory(engine):
    return sessionmaker(engine)


@pytest.fixture()
def repo(factory) -> PostgresRefreshTokenRepository:
    return PostgresRefreshTokenRepository(factory)


def _seed_member(engine) -> None:
    with engine.begin() as conn:
        for member_id, subject in ((MEMBER_ID, "tx-boundary-1"), (OTHER_MEMBER_ID, "tx-boundary-2")):
            conn.execute(
                text(
                    """
                    insert into members (id, name, oauth_provider, oauth_subject, status)
                    values (:id, '경계 회귀', 'google', :subject, 'active')
                    """
                ),
                {"id": str(member_id), "subject": subject},
            )


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text("delete from refresh_tokens where member_id in (:m1, :m2)"),
            {"m1": str(MEMBER_ID), "m2": str(OTHER_MEMBER_ID)},
        )
        conn.execute(
            text("delete from members where id in (:m1, :m2)"),
            {"m1": str(MEMBER_ID), "m2": str(OTHER_MEMBER_ID)},
        )


def _token_ids(engine) -> set[UUID]:
    with engine.connect() as conn:
        return {
            row["id"]
            for row in conn.execute(
                text("select id from refresh_tokens where member_id in (:m1, :m2)"),
                {"m1": str(MEMBER_ID), "m2": str(OTHER_MEMBER_ID)},
            ).mappings()
        }


def _token(token_id: UUID, *, member_id: UUID = MEMBER_ID) -> RefreshToken:
    return RefreshToken.issue(id=token_id, member_id=member_id, now=_now(), ttl=TTL)


# ---------------------------------------------------------------------------
# 합류
# ---------------------------------------------------------------------------


def test_a_nested_unit_of_work_joins_the_same_session_and_commits_once(engine, factory, repo):
    """중첩은 합류다 — 안쪽 블록이 끝나도 아직 아무것도 커밋되지 않는다.

    안쪽 블록 안에서 행이 이미 보이면(커밋됐다면) 합류가 아니라 별도 트랜잭션이라는 뜻이고,
    그러면 바깥이 롤백해도 그 행이 남는다.
    """
    with SqlAlchemyUnitOfWork(factory):
        outer_session = current_session()
        with SqlAlchemyUnitOfWork(factory):
            assert current_session() is outer_session, "안쪽이 세션을 새로 열었다"
            repo.create(_token(TOKEN_A))
        assert _token_ids(engine) == set(), "안쪽 블록을 나오며 커밋됐다 — 합류가 아니다"

    assert _token_ids(engine) == {TOKEN_A}


def test_a_nested_write_tx_joins_the_same_session_and_commits_once(engine, factory, repo):
    """`write_tx` 도 자기 밑으로 경계를 전파한다 — 저장소 조립이 원자인 근거다."""
    with write_tx(factory) as outer_session:
        with write_tx(factory) as inner_session:
            assert inner_session is outer_session
            repo.create(_token(TOKEN_A))
        assert _token_ids(engine) == set(), "안쪽 write_tx 가 커밋했다"

    assert _token_ids(engine) == {TOKEN_A}


# ---------------------------------------------------------------------------
# 삼킴 — rollback-only 딱지
# ---------------------------------------------------------------------------


def test_a_swallowed_failure_inside_a_nested_boundary_leaves_no_row(engine, factory, repo):
    """**이 파일의 핵심.** 안쪽이 죽었고 호출자가 그 예외를 삼켰는데도 아무것도 안 남는다.

    안쪽 블록은 롤백을 실행할 권한이 없다(자기 세션이 아니고, 바깥은 아직 쓸 것이 남았을 수
    있다). 그래서 실패가 위로 전달되는 통로가 예외 하나뿐인데 `except` 가 그것을 끊는다.
    딱지가 두 번째 통로다 — 최상위는 정상 종료했더라도 그 값을 보고 커밋을 거부한다.

    딱지가 없다면 여기서 `TOKEN_A` 가 **커밋된 채 남는다**: 최상위는 `exc_type=None` 을
    받아 "잘 끝났다"로 읽기 때문이다.
    """
    with pytest.raises(TransactionRolledBack):
        with SqlAlchemyUnitOfWork(factory):
            repo.create(_token(TOKEN_A))  # 바깥이 쓴 행 — 이것도 함께 사라져야 한다
            try:
                with SqlAlchemyUnitOfWork(factory):
                    repo.create(_token(TOKEN_B, member_id=OTHER_MEMBER_ID))
                    raise ValueError("안쪽이 죽었다")
            except ValueError:
                pass  # 호출자가 삼킨다

    assert _token_ids(engine) == set(), "삼킨 실패가 조용히 커밋됐다"


def test_a_swallowed_failure_inside_a_nested_write_tx_leaves_no_row(engine, factory, repo):
    """딱지는 `write_tx` 에도 같은 규칙으로 붙는다 — 두 부품의 계약이 갈리면 안 된다."""
    with pytest.raises(TransactionRolledBack):
        with write_tx(factory):
            repo.create(_token(TOKEN_A))
            try:
                with write_tx(factory):
                    repo.create(_token(TOKEN_B, member_id=OTHER_MEMBER_ID))
                    raise ValueError("안쪽이 죽었다")
            except ValueError:
                pass

    assert _token_ids(engine) == set()


def test_a_failure_that_propagates_rolls_the_whole_boundary_back(engine, factory, repo):
    """삼키지 않으면 예외 통로만으로도 전체가 되감긴다 — 딱지는 그 경우의 보험이다."""
    with pytest.raises(ValueError):
        with SqlAlchemyUnitOfWork(factory):
            repo.create(_token(TOKEN_A))
            with SqlAlchemyUnitOfWork(factory):
                repo.create(_token(TOKEN_B, member_id=OTHER_MEMBER_ID))
                raise ValueError("안쪽이 죽었고 아무도 안 삼켰다")

    assert _token_ids(engine) == set()


# ---------------------------------------------------------------------------
# 뒷정리
# ---------------------------------------------------------------------------


def test_the_ambient_session_is_clean_after_a_rolled_back_boundary(factory, repo):
    """경계를 빠져나온 뒤 흔적이 없어야 한다 — 남으면 다음 요청이 죽은 세션을 물려받는다.

    깊이 카운터를 쓰는 구현이라 되돌리기를 한 번 빠뜨리면 여기가 잡는다: 합류를 한 번 하고
    나온 뒤에도 깊이가 0으로 안 돌아가면, 다음 최상위 블록이 자기를 손님으로 착각해 **영영
    커밋하지 않는다.**
    """
    assert current_session() is None

    with pytest.raises(TransactionRolledBack):
        with SqlAlchemyUnitOfWork(factory):
            try:
                with SqlAlchemyUnitOfWork(factory):
                    raise ValueError("안쪽이 죽었다")
            except ValueError:
                pass

    assert current_session() is None

    # 되돌리기가 성립했는지는 "다음 경계가 정상 커밋되는가"로 재는 것이 결정적이다.
    with SqlAlchemyUnitOfWork(factory):
        repo.create(_token(TOKEN_A))
    assert current_session() is None
