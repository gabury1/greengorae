"""RefreshToken 정본 슬롯의 실 DB 회귀 (#5 전환의 그물).

**왜 이 파일이 먼저 생겼나.** 전환 전 이 저장소를 재는 것은 FakeSession 단위 테스트
뿐이었다 — SQL 을 발행하지 않으므로 술어가 실제로 행을 고르는지, 락이 걸리는지, 부분
유니크(`uq_refresh_tokens_active_member`)가 지켜지는지를 **원리적으로** 못 잰다.
그물 없이 옮기면 깨져도 초록이다(배치표 5의 첫 줄 경고).

여기서 재는 것 — 파일럿이 만든 **그물 3종** + 이 도메인 고유의 계약:
  · 복원 충실도  비-기본값을 심고 no-op mutate → 행 전체 불변
  · 락 행동      스레드 2 + 배리어 + 콜백 체류로 lost update 재현
  · 컬럼 드리프트 `tests/unit/test_orm_conventions.py` 의 AST 래칫이 진다(여기 아님)
  · 폐기 토큰 반환 계약 — 재사용 탐지가 매달려 있다
  · 발급·회전 **조립**의 원자성 — 실패한 회전의 새 행이 남으면 안 된다
  · `revoked_at`/`created_at` 이 **앱 시계**(엔티티 값)로 저장되는지 (clock 규약 §4)

**2026-08-02: 원자 `issue`·`rotate` 가 걷혔다.** 그 둘이 하던 일은 이제 조립이다 —
`UnitOfWork` 블록 안에서 `find_all`(활성 필터) → `update`(엔티티 폐기 전이) → `create`.
그래서 이 파일의 "원자" 절도 **조립을 그대로 돌리는** 헬퍼(`_issue` · `_rotate`)로 바뀌었다.
그 헬퍼는 프로덕션 호출부(`domain/services/auth_service._issue_session_token_pair` ·
`application/auth/refresh_token_usecase`)와 같은 순서를 적는다 — 실 DB 가 필요한 것은
**락과 술어와 제약**이고, 그 위의 배선은 usecase 단위 테스트가 잰다.

NOTE 조립을 여기서 다시 적는 대가가 있다: 프로덕션 순서가 바뀌어도 이 파일은 안 빨개진다.
그 어긋남을 잡는 것은 `tests/unit/test_auth_usecases.py` 의 `*_in_transaction` 어서션이다.

로컬 Postgres(compose)가 떠 있을 때만 실행 — 없으면 skip.
가드 계약(스킵/실패 조건)은 `tests/integration/conftest.py` 한 곳에 있다.
"""

from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.common.error import AppException, AuthErrorCode
from app.core.adapters.outbound.persistence.repositories.postgres_refresh_token_repository import (
    PostgresRefreshTokenRepository,
)
from app.core.adapters.outbound.persistence.sqlalchemy_unit_of_work import SqlAlchemyUnitOfWork
from app.core.domain.models.auth.refresh_token import RefreshToken

from tests.integration.conftest import DB_URL, make_integration_engine

MEMBER_ID = UUID("019710aa-0000-7000-8000-0000000000a1")
OTHER_MEMBER_ID = UUID("019710aa-0000-7000-8000-0000000000a2")

# NOTE `refresh_tokens.id` 는 **uuid4** 다 — 다른 11개 엔티티의 PK(uuid7)와 다르다.
# 그 값이 JWT 페이로드의 `jti` 로 나가 저장된 행과 같아야 하기 때문이고, 그래서
# `RefreshToken.issue` 만 식별자를 인자로 받는다(엔티티 docstring). 아래 상수도 uuid4
# 모양으로 둔다 — uuid7 로 바꿔 적으면 다음 사람이 그 예외를 못 본다.
TOKEN_A = UUID("6f1d3a10-0000-4000-8000-0000000000b1")
TOKEN_B = UUID("6f1d3a10-0000-4000-8000-0000000000b2")
TOKEN_C = UUID("6f1d3a10-0000-4000-8000-0000000000b3")

TTL = timedelta(days=60)


def _now() -> datetime:
    # 초 미만을 버린다 — Postgres `timestamptz` 는 마이크로초까지 보존하지만, 앱 시계
    # 값이 그대로 저장됐는지를 `==` 로 재려면 왕복에서 흔들릴 여지를 줄이는 편이 낫다.
    return datetime.now(timezone.utc).replace(microsecond=0)


@pytest.fixture()
def engine():
    engine = make_integration_engine(DB_URL)
    _cleanup(engine)
    _seed_members(engine)
    yield engine
    _cleanup(engine)
    engine.dispose()


@pytest.fixture()
def repo(engine) -> PostgresRefreshTokenRepository:
    return PostgresRefreshTokenRepository(sessionmaker(engine))


@pytest.fixture()
def uow(engine) -> SqlAlchemyUnitOfWork:
    # 실물 경계다 — 가짜를 쓰면 "합류한다"(`write_tx` 의 `ContextVar`)가 안 재진다.
    # 저장소와 **같은 엔진**이어야 같은 트랜잭션이 된다.
    return SqlAlchemyUnitOfWork(sessionmaker(engine))


def _issue(repo: PostgresRefreshTokenRepository, uow: SqlAlchemyUnitOfWork, token: RefreshToken) -> None:
    """구 원자 `issue` 와 같은 결과를 내는 **조립** — 프로덕션(`auth_service`)과 같은 순서.

    선행 활성 토큰을 걷을 때 만료 여부를 안 본다: 만료된 활성 행도 부분 유니크
    `uq_refresh_tokens_active_member` 의 슬롯을 차지하므로 걷지 않으면 INSERT 가 터진다.
    """
    with uow:
        for prior in repo.find_all(member_id=token.member_id, revoked_at=None):
            repo.update(prior.id, lambda entity: entity.revoke(now=token.created_at))
        repo.create(token)


def _rotate(
    repo: PostgresRefreshTokenRepository,
    uow: SqlAlchemyUnitOfWork,
    old_id: UUID,
    new_token: RefreshToken,
) -> None:
    """정본 슬롯을 그대로 태운다 — 프로덕션이 부르는 것과 같은 한 문장이다.

    2026-08-05 전에는 여기가 `with uow: update + create` **조립 사본**이었고, docstring 이
    스스로 "프로덕션과 같은 순서"라고 주장했다. 그 주장이 낡으면 이 그물은 아무도 안 도는
    코드를 재게 된다. 지금은 슬롯이 그 조립을 지므로 사본이 필요 없다.

    `uow` 인자는 남는다 — 이 슬롯은 `write_tx` 로 주변 트랜잭션에 **합류**하므로, 경쟁
    시나리오가 워커마다 자기 경계를 쥐는 모양을 그대로 유지한다.
    """
    with uow:
        repo.rotate_active(old_id, new_token, now=new_token.created_at)


def _seed_members(engine) -> None:
    with engine.begin() as conn:
        for member_id, subject in ((MEMBER_ID, "auth-db-1"), (OTHER_MEMBER_ID, "auth-db-2")):
            conn.execute(
                text(
                    """
                    insert into members (id, name, oauth_provider, oauth_subject, status)
                    values (:id, '리프레시 회귀', 'google', :subject, 'active')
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


def _row(engine, token_id: UUID) -> dict | None:
    with engine.connect() as conn:
        row = (
            conn.execute(text("select * from refresh_tokens where id = :id"), {"id": str(token_id)})
            .mappings()
            .one_or_none()
        )
    return dict(row) if row is not None else None


def _rows_of(engine, member_id: UUID) -> list[dict]:
    with engine.connect() as conn:
        return [
            dict(row)
            for row in conn.execute(
                text("select * from refresh_tokens where member_id = :m order by created_at, id"),
                {"m": str(member_id)},
            ).mappings()
        ]


def _token(token_id: UUID, *, member_id: UUID = MEMBER_ID, now: datetime | None = None) -> RefreshToken:
    return RefreshToken.issue(id=token_id, member_id=member_id, now=now or _now(), ttl=TTL)


# ---------------------------------------------------------------------------
# C create + 발급 조립
# ---------------------------------------------------------------------------


def test_create_stores_every_entity_field_including_the_app_clock_timestamps(engine, repo):
    """엔티티가 들고 온 값이 그대로 행이 된다 — 시각 둘도 **앱 시계**다.

    `created_at` 에 `server_default now()` 가 붙어 있어 "안 넣어도 채워진다"가 성립하는
    자리라, 값을 안 재면 어댑터가 그 컬럼을 `.values()` 에서 빼도 초록이 된다
    (컬럼 드리프트의 전형 — 래칫이 키를, 여기가 값을 잰다).
    """
    now = _now() - timedelta(hours=3)
    token = _token(TOKEN_A, now=now)

    created = repo.create(token)

    row = _row(engine, TOKEN_A)
    assert row is not None
    assert row["member_id"] == MEMBER_ID
    assert row["expires_at"] == now + TTL
    assert row["revoked_at"] is None
    assert row["created_at"] == now, "created_at 이 DB 시계로 찍혔다 — 엔티티 값이 버려졌다"
    # 반환은 RETURNING 행으로 재구성한 엔티티다(정본 C 규칙).
    assert created == RefreshToken(**row)


def test_create_rejects_a_second_active_token_for_the_same_member(engine, repo):
    """부분 유니크가 **실재한다** — 그래서 발급 조립이 선행 토큰을 먼저 걷어야 한다.

    이 제약이 없으면 "걷기를 빠뜨렸다"가 조용한 데이터 상태(활성 토큰 둘)로 남는다.
    포트 `create` docstring 의 Raises 절이 가리키는 자리이기도 하다.
    """
    repo.create(_token(TOKEN_A))

    with pytest.raises(Exception):
        repo.create(_token(TOKEN_B))

    assert len(_rows_of(engine, MEMBER_ID)) == 1


def test_issue_assembly_revokes_the_members_active_token_in_the_same_transaction(engine, repo, uow):
    """ "회원당 활성 토큰 1개" — 부분 유니크가 실재하므로 두 문장이 갈리면 터진다."""
    first_now = _now() - timedelta(days=1)
    second_now = _now()
    _issue(repo, uow, _token(TOKEN_A, now=first_now))

    _issue(repo, uow, _token(TOKEN_B, now=second_now))

    rows = {row["id"]: row for row in _rows_of(engine, MEMBER_ID)}
    assert set(rows) == {TOKEN_A, TOKEN_B}
    assert rows[TOKEN_A]["revoked_at"] == second_now, (
        "선행 토큰의 폐기 시각이 새 토큰의 발급 시각(앱 시계)이 아니다 — "
        "`func.now()` 로 되돌아가면 한 컬럼이 두 시계로 갈린다(clock 규약 §4 (c))"
    )
    assert rows[TOKEN_B]["revoked_at"] is None


def test_issue_assembly_does_not_touch_another_members_active_token(engine, repo, uow):
    """걷는 축은 `member_id` 다 — 남의 세션을 끊으면 안 된다."""
    _issue(repo, uow, _token(TOKEN_A, member_id=OTHER_MEMBER_ID))

    _issue(repo, uow, _token(TOKEN_B, member_id=MEMBER_ID))

    assert _row(engine, TOKEN_A)["revoked_at"] is None


def test_issue_assembly_is_one_transaction_so_a_failed_insert_leaves_no_revocation(engine, repo, uow):
    """INSERT 가 터지면 선행 폐기도 롤백된다 — 갈리면 "폐기만 되고 새 토큰은 없는" 로그아웃이다.

    같은 id 를 두 번 발급해 PK 위반을 만든다. `UnitOfWork` 가 없었다면(저장소마다 자기
    트랜잭션) 첫 토큰은 폐기된 채로 남고 회원은 세션을 잃는다 — 이 테스트가 재는 것은
    `write_tx` 가 주변 세션에 **합류**해서 커밋을 안 한다는 그 계약이다.
    """
    _issue(repo, uow, _token(TOKEN_A))
    before = _row(engine, TOKEN_A)

    with pytest.raises(Exception):
        # TOKEN_A 를 다시 발급 → 선행 폐기 UPDATE 는 성공하지만 INSERT 가 PK 위반.
        _issue(repo, uow, _token(TOKEN_A))

    assert _row(engine, TOKEN_A) == before, "INSERT 실패인데 선행 폐기가 커밋됐다"


def test_replace_active_is_atomic_without_an_outer_unit_of_work(engine, repo):
    """**운영 경로 모양이다 — `UnitOfWork` 없이 슬롯을 직접 부른다.**

    발급 경로 넷(`social_login_usecase` · `dev_auth_token_usecase` · `join_store_usecase` ·
    `refresh_token_usecase`)은 전부 UoW 밖에서 이 슬롯을 부른다. 그래서 위의 `_issue`
    조립(`with uow:` 로 감싼)은 이 경로를 **원리적으로 못 잰다** — 감싸는 순간 안쪽 세 문장이
    같은 세션에 합류하므로, 슬롯이 스스로 경계를 지는지는 재지지 않는다.

    슬롯이 경계를 안 지면 폐기 UPDATE 가 먼저 커밋되고 INSERT 만 실패해서, 요청은 실패하는데
    회원의 기존 refresh 세션만 끊긴다.
    """
    first_now = _now() - timedelta(days=1)
    repo.replace_active(MEMBER_ID, _token(TOKEN_A, now=first_now), now=first_now)
    before = _row(engine, TOKEN_A)
    assert before["revoked_at"] is None  # 폐기 대상이 실제로 활성인지 먼저 확인

    with pytest.raises(Exception):
        # 같은 id 를 다시 발급 → 선행 폐기 UPDATE 는 성공하지만 INSERT 가 PK 위반이다
        # (위 `test_issue_assembly_is_one_transaction_…` 과 같은 주입 방식).
        repo.replace_active(MEMBER_ID, _token(TOKEN_A), now=_now())

    assert _row(engine, TOKEN_A) == before, "INSERT 실패인데 선행 폐기가 커밋됐다"


def test_issue_assembly_leaves_revoked_rows_alone(engine, repo, uow):
    """폐기는 삭제가 아니라 상태 전이다 — 걷기 필터가 `revoked_at IS NULL` 이어야 한다.

    필터가 빠지면 최초 폐기 시각이 새 로그인마다 덮여 감사 로그의 근거가 무너진다.
    """
    first_now = _now() - timedelta(days=2)
    second_now = _now() - timedelta(days=1)
    _issue(repo, uow, _token(TOKEN_A, now=first_now))
    _issue(repo, uow, _token(TOKEN_B, now=second_now))

    _issue(repo, uow, _token(TOKEN_C, now=_now()))

    assert _row(engine, TOKEN_A)["revoked_at"] == second_now, "이미 폐기된 행의 최초 시각이 덮였다"


# ---------------------------------------------------------------------------
# R find_all — 3어휘 필터
# ---------------------------------------------------------------------------


def test_find_all_without_the_filter_returns_revoked_rows_too(engine, repo, uow):
    """`UNSET` 은 술어를 안 건다 — `None`(IS NULL)과 뜻이 다르다."""
    _issue(repo, uow, _token(TOKEN_A, now=_now() - timedelta(days=1)))
    _issue(repo, uow, _token(TOKEN_B))

    assert [token.id for token in repo.find_all(member_id=MEMBER_ID)] == [TOKEN_A, TOKEN_B]
    assert [token.id for token in repo.find_all(member_id=MEMBER_ID, revoked_at=None)] == [TOKEN_B]


def test_find_all_is_bounded_by_the_member(engine, repo, uow):
    """경계가 `member_id` 다 — 빠지면 남의 토큰이 섞여 걷힌다."""
    _issue(repo, uow, _token(TOKEN_A, member_id=OTHER_MEMBER_ID))
    _issue(repo, uow, _token(TOKEN_B, member_id=MEMBER_ID))

    assert [token.id for token in repo.find_all(member_id=MEMBER_ID)] == [TOKEN_B]


# ---------------------------------------------------------------------------
# R find
# ---------------------------------------------------------------------------


def test_find_returns_the_stored_row_as_an_entity(engine, repo):
    now = _now()
    repo.create(_token(TOKEN_A, now=now))

    found = repo.find(TOKEN_A)

    assert found == RefreshToken(
        id=TOKEN_A,
        member_id=MEMBER_ID,
        expires_at=now + TTL,
        revoked_at=None,
        created_at=now,
    )


def test_find_returns_revoked_tokens_too_because_reuse_detection_depends_on_it(engine, repo, uow):
    """NOTE 계약이다. 여기에 `revoked_at IS NULL` 술어가 붙으면 재사용 탐지가 죽는다.

    `RefreshTokenUsecase` 는 폐기된 행을 **읽어야** `auth_token_reuse` security 로그를
    남기고 `AUTH_REFRESH_TOKEN_REVOKED` 를 준다. 술어가 붙으면 그 경로가 조용히
    `AUTH_TOKEN_INVALID`(위조)로 바뀌고 탐지 로그가 사라진다 — 응답 코드만 보는
    테스트는 401 둘을 구별하지 못하므로 여기서 저장소 계약으로 못박는다.
    """
    now = _now()
    _issue(repo, uow, _token(TOKEN_A, now=now))
    _issue(repo, uow, _token(TOKEN_B))  # TOKEN_A 가 폐기된다

    found = repo.find(TOKEN_A)

    assert found is not None, "폐기된 토큰이 None 으로 사라졌다 — 재사용 탐지가 죽는다"
    assert found.is_revoked()
    assert found.created_at == now


def test_find_returns_none_only_when_the_row_is_absent(repo):
    assert repo.find(TOKEN_C) is None


# ---------------------------------------------------------------------------
# 회전 조립 — 구 원자 `rotate` 의 CAS 가 U 의 락 + 엔티티 전이로 갈린 자리
# ---------------------------------------------------------------------------


def test_rotate_assembly_revokes_the_named_row_and_inserts_the_next(engine, repo, uow):
    _issue(repo, uow, _token(TOKEN_A))
    rotate_now = _now()

    _rotate(repo, uow, TOKEN_A, _token(TOKEN_B, now=rotate_now))

    assert _row(engine, TOKEN_A)["revoked_at"] == rotate_now
    assert _row(engine, TOKEN_B)["revoked_at"] is None


def test_rotate_assembly_of_an_already_revoked_token_raises_and_commits_nothing(engine, repo, uow):
    """재사용 거절. 실패하면 새 행이 **커밋되면 안 된다** — 그게 재사용 탐지의 값이다.

    구 슬롯은 `rowcount != 1` 로 판정했고 지금은 `RefreshToken.revoke_for_rotation` 이
    한다. 밖에서 보이는 계약(에러 코드 · 새 행 없음)은 같아야 한다.
    """
    _issue(repo, uow, _token(TOKEN_A))
    _rotate(repo, uow, TOKEN_A, _token(TOKEN_B))

    with pytest.raises(AppException) as exc_info:
        _rotate(repo, uow, TOKEN_A, _token(TOKEN_C))

    assert exc_info.value.error_code == AuthErrorCode.AUTH_REFRESH_TOKEN_REVOKED
    assert _row(engine, TOKEN_C) is None, "실패한 회전의 새 행이 커밋됐다"


def test_rotate_active_is_atomic_without_an_outer_unit_of_work(engine, repo):
    """짝인 `replace_active` 와 같은 이유로 UoW 없이 잰다 — 회전도 운영 경로가 UoW 밖이다.

    `refresh_token_usecase` docstring 이 *"트랜잭션을 열지 않는다. 폐기+삽입은 저장 불변식이라
    `rotate_active` 가 진다"* 고 적어놨다. 그 주장을 여기서 잰다.

    실패 지점이 위 재사용 거절 테스트와 다르다: 저쪽은 **폐기 단계**가 거절되므로 삽입이
    아예 발행되지 않아, 슬롯이 경계를 안 져도 초록이 난다. 여기는 폐기가 성공한 **뒤** 삽입이
    터지는 순서라, 두 문장이 한 경계 안에 있는지가 그대로 드러난다.
    """
    first_now = _now() - timedelta(days=1)
    repo.replace_active(MEMBER_ID, _token(TOKEN_A, now=first_now), now=first_now)
    before = _row(engine, TOKEN_A)
    assert before["revoked_at"] is None

    with pytest.raises(Exception):
        # 새 토큰의 id 를 회전 대상과 같게 준다 → 폐기 UPDATE 성공 후 INSERT 가 PK 위반.
        repo.rotate_active(TOKEN_A, _token(TOKEN_A), now=_now())

    assert _row(engine, TOKEN_A) == before, "INSERT 실패인데 회전 폐기가 커밋됐다"


def test_rotate_assembly_of_an_unknown_token_raises_token_invalid(repo, uow):
    """부재 코드가 갈렸다 — 구 `rotate` 는 `AUTH_REFRESH_TOKEN_REVOKED` 였다.

    U 슬롯은 부재를 `AUTH_TOKEN_INVALID` 로 말한다(0행이면 이유를 구별할 수 없던 구
    조건부 UPDATE 와 달리, 여기서는 "행이 없다"가 그대로 보인다). wire 는 안 바뀐다 —
    `RefreshTokenUsecase` 가 바로 앞의 `find` 에서 같은 코드로 이미 걸러낸다.
    """
    with pytest.raises(AppException) as exc_info:
        _rotate(repo, uow, TOKEN_C, _token(TOKEN_B))

    assert exc_info.value.error_code == AuthErrorCode.AUTH_TOKEN_INVALID


def test_concurrent_rotate_of_the_same_token_lets_exactly_one_win(engine, repo, uow):
    """탈취 토큰의 동시 재사용 — **CAS 등가성을 여기서 잰다.**

    구 슬롯의 보장은 조건부 UPDATE 의 rowcount 였다. 그것을 U 의 `SELECT … FOR UPDATE`
    + `revoke_for_rotation` 이 대신 준다는 주장은 믿음이 아니라 측정 대상이다:
    락을 얻은 뒤 최신 커밋본으로 복원하지 않으면(예: 잠그기 전에 읽은 행을 쓰면) 둘 다
    "폐기 안 됨"을 보고 승자가 둘이 된다.

    부분 유니크(`uq_refresh_tokens_active_member`)도 함께 걸린다: 둘 다 성공하면 회원에게
    활성 토큰이 2개가 되어 인덱스가 터진다. 즉 이 판정은 결정적이다.

    NOTE 스레드마다 **자기 `UnitOfWork`** 를 쓴다. 경계 상태는 `ContextVar` 라 스레드마다
    갈리지만, 같은 인스턴스를 공유하면 `__exit__` 의 `self._session` 이 서로를 덮는다.
    """
    _issue(repo, uow, _token(TOKEN_A))
    start = threading.Barrier(2)
    outcomes: list[BaseException | None] = []
    lock = threading.Lock()

    def _worker(new_id: UUID):
        def _run():
            worker_uow = SqlAlchemyUnitOfWork(sessionmaker(engine))
            try:
                start.wait(timeout=10)
                _rotate(repo, worker_uow, TOKEN_A, _token(new_id))
                result: BaseException | None = None
            except BaseException as exc:  # noqa: BLE001 — 삼키면 초록으로 위장된다
                result = exc
            with lock:
                outcomes.append(result)

        return threading.Thread(target=_run)

    threads = [_worker(TOKEN_B), _worker(TOKEN_C)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
        assert not thread.is_alive()

    winners = [outcome for outcome in outcomes if outcome is None]
    assert len(winners) == 1, f"동시 회전에서 승자가 하나가 아니다: {outcomes}"
    losers = [outcome for outcome in outcomes if outcome is not None]
    assert isinstance(losers[0], AppException)
    assert losers[0].error_code == AuthErrorCode.AUTH_REFRESH_TOKEN_REVOKED, (
        "진 쪽이 재사용 거절이 아닌 다른 이유로 실패했다 — 락이 아니라 유니크 위반에 "
        "기대고 있다는 뜻이고, 그러면 회전 실패가 무번역 500 이 된다"
    )
    active = [row for row in _rows_of(engine, MEMBER_ID) if row["revoked_at"] is None]
    assert len(active) == 1


# ---------------------------------------------------------------------------
# U update — 복원 충실도 · 멱등 · 락
# ---------------------------------------------------------------------------


def test_update_with_a_noop_mutate_leaves_the_whole_row_unchanged(engine, repo):
    """복원 충실도. 비-기본값을 심고 아무것도 안 바꾸면 **행 전체**가 그대로여야 한다.

    U 는 통짜 UPDATE 라 복원이 한 칸이라도 어긋나면 그 값이 그대로 저장된다. 컬럼을
    하나씩 세는 대신 행을 통째로 비교한다 — 컬럼이 늘어도 이 어서션은 안 썩는다.
    """
    issued = _now() - timedelta(days=7)
    repo.create(_token(TOKEN_A, now=issued))
    revoked_at = issued + timedelta(days=1)
    repo.update(TOKEN_A, lambda token: token.revoke(now=revoked_at))
    before = _row(engine, TOKEN_A)
    assert before["revoked_at"] == revoked_at  # 비-기본값이 실제로 심겼는지 먼저 확인

    returned = repo.update(TOKEN_A, lambda token: None)

    assert _row(engine, TOKEN_A) == before, "no-op mutate 가 행을 바꿨다 — 복원이 저장값과 다르다"
    assert returned == RefreshToken(**before)


def test_update_revoke_is_idempotent_and_preserves_the_first_revoked_at(engine, repo):
    """구 `coalesce(revoked_at, now())` 백스톱이 사라진 자리 — 대신 락 + 엔티티가 진다."""
    repo.create(_token(TOKEN_A))
    first = _now()
    repo.update(TOKEN_A, lambda token: token.revoke(now=first))

    repo.update(TOKEN_A, lambda token: token.revoke(now=first + timedelta(days=1)))

    assert _row(engine, TOKEN_A)["revoked_at"] == first, "두 번째 폐기가 최초 시각을 덮었다"


def test_update_raises_token_invalid_when_the_row_is_absent(repo):
    """0행 무음의 소멸 — 구 `revoke_refresh_token` 은 없는 대상도 조용히 성공했다."""
    with pytest.raises(AppException) as exc_info:
        repo.update(TOKEN_C, lambda token: token.revoke(now=_now()))

    assert exc_info.value.error_code == AuthErrorCode.AUTH_TOKEN_INVALID


def test_update_propagates_the_callback_exception_without_writing(engine, repo):
    repo.create(_token(TOKEN_A))
    before = _row(engine, TOKEN_A)

    class _Boom(RuntimeError):
        pass

    def _explode(token: RefreshToken) -> None:
        raise _Boom()

    with pytest.raises(_Boom):
        repo.update(TOKEN_A, _explode)

    assert _row(engine, TOKEN_A) == before


def test_concurrent_update_serializes_on_the_row_lock(engine, repo):
    """락 행동. 배리어는 **콜백 안이 아니라 `update()` 호출 직전**에 둔다.

    콜백 안에 두면 락에 막힌 스레드가 배리어에 도달하지 못해 교착한다(파일럿 판례).
    한쪽은 폐기, 다른 쪽은 만료 연장을 한다 — 락이 없으면 둘 다 같은 저장값을 복원해
    나중에 커밋한 쪽이 상대의 변경을 옛 값으로 덮는다(lost update).
    """
    _HOLD = 0.5
    issued = _now() - timedelta(days=1)
    repo.create(_token(TOKEN_A, now=issued))
    revoked_at = issued + timedelta(hours=1)
    extended = issued + TTL + timedelta(days=30)
    start = threading.Barrier(2)
    failures: list[BaseException] = []

    def _worker(apply):
        def _mutate(token: RefreshToken) -> None:
            time.sleep(_HOLD)  # (2) 복원 ~ (4) UPDATE 사이를 벌려 경합 창을 연다
            apply(token)

        def _run():
            try:
                start.wait(timeout=10)
                repo.update(TOKEN_A, _mutate)
            except BaseException as exc:  # noqa: BLE001 — 스레드에서 삼키면 초록으로 위장된다
                failures.append(exc)

        return threading.Thread(target=_run)

    def _extend(token: RefreshToken) -> None:
        # 엔티티에 만료 연장 메서드가 없다(발급 → 폐기 한 방향이 설계다). 락을 재는
        # 것이 목적이라 필드를 직접 대입한다 — 프로덕션 콜백은 엔티티 메서드만 부른다.
        token.expires_at = extended

    threads = [_worker(lambda token: token.revoke(now=revoked_at)), _worker(_extend)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
        assert not thread.is_alive(), "U 스레드가 안 끝났다 — 락 대기가 풀리지 않았을 수 있다"

    assert failures == []
    persisted = _row(engine, TOKEN_A)
    assert persisted["revoked_at"] == revoked_at, "동시 U 가 폐기를 유실했다(lost update)"
    assert persisted["expires_at"] == extended, "동시 U 가 만료 연장을 유실했다(lost update)"


# ---------------------------------------------------------------------------
# 엔티티 팩토리가 실제로 불리는가
# ---------------------------------------------------------------------------


def test_the_repository_round_trip_goes_through_the_entity_factory(engine, repo):
    """`RefreshToken.issue` 가 만료를 산정하고, 저장·복원이 그 값을 그대로 왕복한다.

    전환 전 이 팩토리는 **프로덕션 호출부가 0** 이었다(포트가 스칼라 셋을 받았다).
    그래서 "만료 = 발급 시각 + TTL" 판단이 엔티티 docstring · 도메인 서비스 · SQL 에
    복제돼 있었고 정본만 안 불렸다. 이 왕복이 그 자리를 잇는다.
    """
    now = _now()
    token = RefreshToken.issue(id=TOKEN_A, member_id=MEMBER_ID, now=now, ttl=TTL)
    repo.create(token)

    restored = repo.find(TOKEN_A)

    assert restored == token
    assert restored.is_usable(now)
    assert not restored.is_usable(now + TTL)  # 만료 정각은 만료로 친다
    assert restored.matches(token_id=TOKEN_A, member_id=MEMBER_ID)
    assert not restored.matches(token_id=TOKEN_A, member_id=uuid4())
