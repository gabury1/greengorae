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
  · `issue`/`rotate` 의 원자성과 CAS — 실패한 회전의 새 행이 남으면 안 된다
  · `revoked_at`/`created_at` 이 **앱 시계**(엔티티 값)로 저장되는지 (clock 규약 §4)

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
from app.core.adapters.outbound.persistence.postgres_auth_repository import PostgresAuthRepository
from app.core.domain.models.auth.refresh_token import RefreshToken

from tests.integration.conftest import DB_URL, make_integration_engine

MEMBER_ID = UUID("019710aa-0000-7000-8000-0000000000a1")
OTHER_MEMBER_ID = UUID("019710aa-0000-7000-8000-0000000000a2")

# ⚠️ `refresh_tokens.id` 는 **uuid4** 다 — 다른 11개 엔티티의 PK(uuid7)와 다르다.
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
def repo(engine) -> PostgresAuthRepository:
    return PostgresAuthRepository(sessionmaker(engine))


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
# 원자 issue
# ---------------------------------------------------------------------------


def test_issue_stores_every_entity_field_including_the_app_clock_timestamps(engine, repo):
    """엔티티가 들고 온 다섯 값이 그대로 행이 된다 — 시각 둘도 **앱 시계**다.

    `created_at` 에 `server_default now()` 가 붙어 있어 "안 넣어도 채워진다"가 성립하는
    자리라, 값을 안 재면 어댑터가 그 컬럼을 `.values()` 에서 빼도 초록이 된다
    (컬럼 드리프트의 전형 — 래칫이 키를, 여기가 값을 잰다).
    """
    now = _now() - timedelta(hours=3)
    token = _token(TOKEN_A, now=now)

    assert repo.issue(token) is None

    row = _row(engine, TOKEN_A)
    assert row is not None
    assert row["member_id"] == MEMBER_ID
    assert row["expires_at"] == now + TTL
    assert row["revoked_at"] is None
    assert row["created_at"] == now, "created_at 이 DB 시계로 찍혔다 — 엔티티 값이 버려졌다"


def test_issue_revokes_the_members_active_token_in_the_same_transaction(engine, repo):
    """ "회원당 활성 토큰 1개" — 부분 유니크가 실재하므로 두 문장이 갈리면 터진다."""
    first_now = _now() - timedelta(days=1)
    second_now = _now()
    repo.issue(_token(TOKEN_A, now=first_now))

    repo.issue(_token(TOKEN_B, now=second_now))

    rows = {row["id"]: row for row in _rows_of(engine, MEMBER_ID)}
    assert set(rows) == {TOKEN_A, TOKEN_B}
    assert rows[TOKEN_A]["revoked_at"] == second_now, (
        "선행 토큰의 폐기 시각이 새 토큰의 발급 시각(앱 시계)이 아니다 — "
        "`func.now()` 로 되돌아가면 한 컬럼이 두 시계로 갈린다(clock 규약 §4 (c))"
    )
    assert rows[TOKEN_B]["revoked_at"] is None


def test_issue_does_not_touch_another_members_active_token(engine, repo):
    """폐기 술어는 `member_id` 로 좁혀져 있다 — 남의 세션을 끊으면 안 된다."""
    repo.issue(_token(TOKEN_A, member_id=OTHER_MEMBER_ID))

    repo.issue(_token(TOKEN_B, member_id=MEMBER_ID))

    assert _row(engine, TOKEN_A)["revoked_at"] is None


def test_issue_is_a_single_transaction_so_a_failed_insert_leaves_no_revocation(engine, repo):
    """INSERT 가 터지면 선행 폐기도 롤백된다 — 갈리면 "폐기만 되고 새 토큰은 없는" 로그아웃이다.

    같은 id 를 두 번 넣어 PK 위반을 만든다. 두 문장이 다른 트랜잭션이었다면 첫 토큰은
    폐기된 채로 남고 회원은 세션을 잃는다.
    """
    repo.issue(_token(TOKEN_A))
    before = _row(engine, TOKEN_A)

    with pytest.raises(Exception):
        # TOKEN_A 를 다시 발급 → 선행 폐기 UPDATE 는 성공하지만 INSERT 가 PK 위반.
        repo.issue(_token(TOKEN_A))

    assert _row(engine, TOKEN_A) == before, "INSERT 실패인데 선행 폐기가 커밋됐다"


# ---------------------------------------------------------------------------
# R find
# ---------------------------------------------------------------------------


def test_find_returns_the_stored_row_as_an_entity(engine, repo):
    now = _now()
    repo.issue(_token(TOKEN_A, now=now))

    found = repo.find(TOKEN_A)

    assert found == RefreshToken(
        id=TOKEN_A,
        member_id=MEMBER_ID,
        expires_at=now + TTL,
        revoked_at=None,
        created_at=now,
    )


def test_find_returns_revoked_tokens_too_because_reuse_detection_depends_on_it(engine, repo):
    """⚠️ 계약이다. 여기에 `revoked_at IS NULL` 술어가 붙으면 재사용 탐지가 죽는다.

    `RefreshTokenUsecase` 는 폐기된 행을 **읽어야** `auth_token_reuse` security 로그를
    남기고 `AUTH_REFRESH_TOKEN_REVOKED` 를 준다. 술어가 붙으면 그 경로가 조용히
    `AUTH_TOKEN_INVALID`(위조)로 바뀌고 탐지 로그가 사라진다 — 응답 코드만 보는
    테스트는 401 둘을 구별하지 못하므로 여기서 저장소 계약으로 못박는다.
    """
    now = _now()
    repo.issue(_token(TOKEN_A, now=now))
    repo.issue(_token(TOKEN_B))  # TOKEN_A 가 폐기된다

    found = repo.find(TOKEN_A)

    assert found is not None, "폐기된 토큰이 None 으로 사라졌다 — 재사용 탐지가 죽는다"
    assert found.is_revoked()
    assert found.created_at == now


def test_find_returns_none_only_when_the_row_is_absent(repo):
    assert repo.find(TOKEN_C) is None


# ---------------------------------------------------------------------------
# 원자 rotate (CAS)
# ---------------------------------------------------------------------------


def test_rotate_revokes_the_named_row_and_inserts_the_next(engine, repo):
    repo.issue(_token(TOKEN_A))
    rotate_now = _now()

    assert repo.rotate(TOKEN_A, _token(TOKEN_B, now=rotate_now)) is None

    assert _row(engine, TOKEN_A)["revoked_at"] == rotate_now
    assert _row(engine, TOKEN_B)["revoked_at"] is None


def test_rotate_of_an_already_revoked_token_raises_and_commits_nothing(engine, repo):
    """CAS 다. rowcount≠1 이면 새 행이 **커밋되면 안 된다** — 그게 재사용 탐지의 전부다."""
    repo.issue(_token(TOKEN_A))
    repo.rotate(TOKEN_A, _token(TOKEN_B))

    with pytest.raises(AppException) as exc_info:
        repo.rotate(TOKEN_A, _token(TOKEN_C))

    assert exc_info.value.error_code == AuthErrorCode.AUTH_REFRESH_TOKEN_REVOKED
    assert _row(engine, TOKEN_C) is None, "실패한 회전의 새 행이 커밋됐다"


def test_rotate_of_an_unknown_token_raises(repo):
    with pytest.raises(AppException) as exc_info:
        repo.rotate(TOKEN_C, _token(TOKEN_B))

    assert exc_info.value.error_code == AuthErrorCode.AUTH_REFRESH_TOKEN_REVOKED


def test_concurrent_rotate_of_the_same_token_lets_exactly_one_win(engine, repo):
    """탈취 토큰의 동시 재사용 — 조건부 UPDATE 의 rowcount 가 승자를 하나로 만든다.

    부분 유니크(`uq_refresh_tokens_active_member`)도 함께 걸린다: 둘 다 성공하면
    회원에게 활성 토큰이 2개가 되어 인덱스가 터진다. 즉 이 판정은 결정적이다.
    """
    repo.issue(_token(TOKEN_A))
    start = threading.Barrier(2)
    outcomes: list[BaseException | None] = []
    lock = threading.Lock()

    def _worker(new_id: UUID):
        def _run():
            try:
                start.wait(timeout=10)
                repo.rotate(TOKEN_A, _token(new_id))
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
    repo.issue(_token(TOKEN_A, now=issued))
    revoked_at = issued + timedelta(days=1)
    repo.update(TOKEN_A, lambda token: token.revoke(now=revoked_at))
    before = _row(engine, TOKEN_A)
    assert before["revoked_at"] == revoked_at  # 비-기본값이 실제로 심겼는지 먼저 확인

    returned = repo.update(TOKEN_A, lambda token: None)

    assert _row(engine, TOKEN_A) == before, "no-op mutate 가 행을 바꿨다 — 복원이 저장값과 다르다"
    assert returned == RefreshToken(**before)


def test_update_revoke_is_idempotent_and_preserves_the_first_revoked_at(engine, repo):
    """구 `coalesce(revoked_at, now())` 백스톱이 사라진 자리 — 대신 락 + 엔티티가 진다."""
    repo.issue(_token(TOKEN_A))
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
    repo.issue(_token(TOKEN_A))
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
    repo.issue(_token(TOKEN_A, now=issued))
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
    repo.issue(token)

    restored = repo.find(TOKEN_A)

    assert restored == token
    assert restored.is_usable(now)
    assert not restored.is_usable(now + TTL)  # 만료 정각은 만료로 친다
    assert restored.matches(token_id=TOKEN_A, member_id=MEMBER_ID)
    assert not restored.matches(token_id=TOKEN_A, member_id=uuid4())
