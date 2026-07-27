"""PostgresAdminAuthRepository 3경로 실 DB 값 경로 테스트.

이 어댑터는 대시보드 엔드포인트 전체의 인증 관문인데, 이 파일이 생기기 전까지
tests/ 어디서도 인스턴스화되지 않았다(생성자를 engine→sessionmaker로 바꿔도 아무
테스트가 안 빨개지던 상태였다 — N2-1이 그 구멍을 메운다). 세 공개 메서드를
로컬 Postgres(compose)에 대고 직접 검증한다 — 없으면 skip.
가드 계약(스킵/실패 조건)은 `tests/integration/conftest.py` 한 곳에 있다.

`members`는 `oauth_provider`·`status`·`withdrawn_at`을 다룬다. 실 DB 제약(측정:
`select conname, pg_get_constraintdef(oid) from pg_constraint where conrelid='members'::regclass`):
- CHECK `ck_members_status` = status ∈ {active, suspended}
- CHECK `ck_members_oauth_provider` = provider ∈ {kakao, naver, google, apple}
- UNIQUE `uq_members_oauth_identity` = (oauth_provider, oauth_subject)
"""

from __future__ import annotations

from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.core.adapters.outbound.persistence.postgres_admin_auth_repository import (
    PostgresAdminAuthRepository,
)

from tests.integration.conftest import make_integration_engine


DB_URL = "postgresql+psycopg://tempio:tempio@localhost:5432/tempio"

# 이 파일 전용 member 네임스페이스(019702c2-…). 다른 통합테스트 시드와 안 겹치게 분리.
BOUND_ADMIN_ID = UUID("019702c2-0000-7000-8000-000000000001")
NON_ADMIN_ID = UUID("019702c2-0000-7000-8000-000000000002")
SUSPENDED_ID = UUID("019702c2-0000-7000-8000-000000000003")
WITHDRAWN_ID = UUID("019702c2-0000-7000-8000-000000000004")
PENDING_ADMIN_ID = UUID("019702c2-0000-7000-8000-000000000005")
PENDING_NON_ADMIN_ID = UUID("019702c2-0000-7000-8000-000000000006")
UNTOUCHED_ADMIN_ID = UUID("019702c2-0000-7000-8000-000000000007")
ANY_EARLIEST_ID = UUID("019702c2-0000-7000-8000-000000000008")
ANY_LATER_ID = UUID("019702c2-0000-7000-8000-000000000009")
ANY_QUALIFIED_ID = UUID("019702c2-0000-7000-8000-00000000000a")
ANY_DISQ_NON_ADMIN_ID = UUID("019702c2-0000-7000-8000-00000000000b")
ANY_DISQ_SUSPENDED_ID = UUID("019702c2-0000-7000-8000-00000000000c")
ANY_DISQ_WITHDRAWN_ID = UUID("019702c2-0000-7000-8000-00000000000d")

ALL_MEMBER_IDS = [
    BOUND_ADMIN_ID,
    NON_ADMIN_ID,
    SUSPENDED_ID,
    WITHDRAWN_ID,
    PENDING_ADMIN_ID,
    PENDING_NON_ADMIN_ID,
    UNTOUCHED_ADMIN_ID,
    ANY_EARLIEST_ID,
    ANY_LATER_ID,
    ANY_QUALIFIED_ID,
    ANY_DISQ_NON_ADMIN_ID,
    ANY_DISQ_SUSPENDED_ID,
    ANY_DISQ_WITHDRAWN_ID,
]


def _make_engine():
    return make_integration_engine(DB_URL, required_tables={"members": ""})


@pytest.fixture()
def engine():
    engine = _make_engine()
    _cleanup(engine)
    yield engine
    _cleanup(engine)
    engine.dispose()


def _cleanup(engine) -> None:
    """이 파일이 시드한 member 행만 지운다. 자식 행(memberships 등)은 시드하지 않으므로
    members 삭제 한 단계로 끝난다(FK 역순이 필요할 자식 없음)."""
    with engine.begin() as conn:
        conn.execute(
            text("delete from members where id = any(cast(:ids as uuid[]))"),
            {"ids": [str(mid) for mid in ALL_MEMBER_IDS]},
        )


def _seed_member(
    engine,
    *,
    member_id: UUID,
    email: str,
    oauth_subject: str,
    is_platform_admin: bool = True,
    status: str = "active",
    withdrawn_at: str | None = None,
    created_at: str | None = None,
    oauth_provider: str = "google",
) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into members (
                    id, email, name, oauth_provider, oauth_subject,
                    is_platform_admin, status, withdrawn_at, created_at
                )
                values (
                    :id, :email, 'N2-1 admin', :provider, :subject,
                    :is_admin, :status, cast(:withdrawn_at as timestamptz),
                    coalesce(cast(:created_at as timestamptz), now())
                )
                """
            ),
            {
                "id": str(member_id),
                "email": email,
                "provider": oauth_provider,
                "subject": oauth_subject,
                "is_admin": is_platform_admin,
                "status": status,
                "withdrawn_at": withdrawn_at,
                "created_at": created_at,
            },
        )


# ────────────────────────────────────────────────────────────────────────────
# find_active_dashboard_admin_by_subject — 재방문 로그인(subject 바인딩 활성 admin)
# ────────────────────────────────────────────────────────────────────────────


def test_find_active_dashboard_admin_by_subject_returns_bound_admin(engine):
    """subject가 바인딩된 활성 platform admin이 세션 값객체로 그대로 나온다."""
    email = "bound.admin@n21.test"
    _seed_member(
        engine,
        member_id=BOUND_ADMIN_ID,
        email=email,
        oauth_subject="n21-bound-subject",
    )
    admin_repo = PostgresAdminAuthRepository(sessionmaker(engine))

    session = admin_repo.find_active_dashboard_admin_by_subject("google", "n21-bound-subject")

    assert session is not None
    assert session.member_id == str(BOUND_ADMIN_ID)
    assert session.email == email


def test_find_active_dashboard_admin_by_subject_excludes_non_qualifying(engine):
    """활성 조건 4개(platform admin·active·미탈퇴·provider 일치)가 전부 걸러낸다.

    각 조건마다 그 하나만 어긋난 행을 고유 subject로 심고 None을 단언한다 —
    어댑터 WHERE의 어느 줄을 지워도 대응 행이 새어 이 테스트가 빨개진다.
    """
    _seed_member(
        engine,
        member_id=BOUND_ADMIN_ID,
        email="control.admin@n21.test",
        oauth_subject="n21-control-subject",
    )
    _seed_member(
        engine,
        member_id=NON_ADMIN_ID,
        email="non.admin@n21.test",
        oauth_subject="n21-non-admin-subject",
        is_platform_admin=False,
    )
    _seed_member(
        engine,
        member_id=SUSPENDED_ID,
        email="suspended.admin@n21.test",
        oauth_subject="n21-suspended-subject",
        status="suspended",
    )
    _seed_member(
        engine,
        member_id=WITHDRAWN_ID,
        email="withdrawn.admin@n21.test",
        oauth_subject="n21-withdrawn-subject",
        withdrawn_at="2026-01-01T00:00:00+00",
    )
    admin_repo = PostgresAdminAuthRepository(sessionmaker(engine))

    # 통제군: 조건을 다 만족하면 나온다.
    assert admin_repo.find_active_dashboard_admin_by_subject("google", "n21-control-subject") is not None
    # is_platform_admin = true
    assert admin_repo.find_active_dashboard_admin_by_subject("google", "n21-non-admin-subject") is None
    # status = 'active'
    assert admin_repo.find_active_dashboard_admin_by_subject("google", "n21-suspended-subject") is None
    # withdrawn_at is null
    assert admin_repo.find_active_dashboard_admin_by_subject("google", "n21-withdrawn-subject") is None
    # oauth_provider 일치 — 올바른 subject라도 provider가 다르면 매칭 안 됨
    assert admin_repo.find_active_dashboard_admin_by_subject("kakao", "n21-control-subject") is None


# ────────────────────────────────────────────────────────────────────────────
# bind_pending_dashboard_admin_by_email — 첫 로그인(pending→subject 승격)
# ────────────────────────────────────────────────────────────────────────────


def test_bind_pending_dashboard_admin_by_email_commits_promotion(engine):
    """`pending:<email>` 자리표시가 실제 subject로 교체되고 그 UPDATE가 커밋된다.

    S4-3 교훈: 같은 세션에서 되읽으면 커밋 안 해도 보인다. 그래서 쓰기는 자체 엔진(및 그 위
    sessionmaker)으로 돌린 뒤 dispose하고, 검증은 **별개 커넥션(fixture 엔진)**으로 되읽는다.
    어댑터의 `write_tx(session_factory)`가 `session.commit()`을 빠뜨리게 바뀌면(커밋 소실)
    이 되읽기가 옛 값을 봐 빨개진다.
    """
    email = "pending.bind@n21.test"
    _seed_member(
        engine,
        member_id=PENDING_ADMIN_ID,
        email=email,
        oauth_subject=f"pending:{email}",
    )

    write_engine = _make_engine()
    try:
        admin_repo = PostgresAdminAuthRepository(sessionmaker(write_engine))
        session = admin_repo.bind_pending_dashboard_admin_by_email("google", email, "n21-real-subject")
    finally:
        write_engine.dispose()

    assert session is not None
    assert session.member_id == str(PENDING_ADMIN_ID)
    assert session.email == email

    # 쓰기 엔진 풀은 이미 dispose됨 — 이 커넥션은 확실히 별개다.
    with engine.connect() as conn:
        row = (
            conn.execute(
                text("select oauth_subject from members where id = :id"),
                {"id": str(PENDING_ADMIN_ID)},
            )
            .mappings()
            .first()
        )

    assert row is not None
    assert row["oauth_subject"] == "n21-real-subject"


def test_bind_pending_dashboard_admin_by_email_no_match_returns_none_and_does_not_mutate(engine):
    """일치하는 pending 행이 없으면 None이고 어떤 행도 건드리지 않는다."""
    _seed_member(
        engine,
        member_id=UNTOUCHED_ADMIN_ID,
        email="untouched.admin@n21.test",
        oauth_subject="n21-untouched-subject",
    )
    admin_repo = PostgresAdminAuthRepository(sessionmaker(engine))

    session = admin_repo.bind_pending_dashboard_admin_by_email(
        "google", "nobody.pending@n21.test", "n21-would-be-subject"
    )

    assert session is None
    with engine.connect() as conn:
        row = (
            conn.execute(
                text("select oauth_subject from members where id = :id"),
                {"id": str(UNTOUCHED_ADMIN_ID)},
            )
            .mappings()
            .first()
        )
    assert row["oauth_subject"] == "n21-untouched-subject"


def test_bind_pending_dashboard_admin_by_email_skips_pending_non_admin(engine):
    """pending 행이 platform admin이 아니면 바인딩되지 않는다(None, 무변화).

    서브쿼리의 `is_platform_admin = true` 조건을 검증한다 — 지우면 이 비-admin pending이
    승격돼 두 단언이 다 빨개진다.
    """
    email = "pending.nonadmin@n21.test"
    _seed_member(
        engine,
        member_id=PENDING_NON_ADMIN_ID,
        email=email,
        oauth_subject=f"pending:{email}",
        is_platform_admin=False,
    )
    admin_repo = PostgresAdminAuthRepository(sessionmaker(engine))

    session = admin_repo.bind_pending_dashboard_admin_by_email("google", email, "n21-real-subject-2")

    assert session is None
    with engine.connect() as conn:
        row = (
            conn.execute(
                text("select oauth_subject from members where id = :id"),
                {"id": str(PENDING_NON_ADMIN_ID)},
            )
            .mappings()
            .first()
        )
    assert row["oauth_subject"] == f"pending:{email}"


# NOTE: `order by created_at asc limit 1` 서브쿼리는 실 DB에서 다중 매칭이 불가능하다 —
# WHERE가 (oauth_provider, oauth_subject=pending:<email>, email)로 좁히는데
# UNIQUE `uq_members_oauth_identity`(oauth_provider, oauth_subject)가 그 조합을 1행으로
# 강제하기 때문. 그래서 정렬/limit 자체를 실 DB로 갈라 세우는 테스트는 만들 수 없다.


# ────────────────────────────────────────────────────────────────────────────
# find_any_active_dashboard_admin — dev 모드용(활성 admin 1명)
# ────────────────────────────────────────────────────────────────────────────
#
# 이 조회는 매장/subject로 좁히지 않는 전역 스캔이라, 실 DB에 이미 있는 활성 admin이
# 섞여 들 수 있다(현재 seed·dev DB에 활성 admin이 있으면 그 행이 최신일 수 있다 —
#   `select email, created_at from members where is_platform_admin and status='active'
#    order by created_at` 로 확인). 따라서 결과가 None임을 단언할 수 없다.
# 대신 시드를 **과거(1999~2000)**로 심어 전역 최소가 확실히 내 행이 되게 만들고,
# 어느 행이 뽑히는지로 정렬·필터를 가른다. (특정 계정·개수를 주석에 박지 않는다 —
#  다른 개발자의 로컬 DB에서 즉시 거짓이 되고 검증할 명령이 없어진다.)


def test_find_any_active_dashboard_admin_returns_earliest(engine):
    """활성 admin 중 created_at 최소 1명 — `order by created_at asc limit 1`.

    두 활성 admin을 1999·2000으로 심으면 전역 최소는 1999 행이다. 정렬이 desc로 뒤집히면
    더 늦은 행(2000 또는 실 DB의 2026 admin)이 나와 빨개진다.
    """
    _seed_member(
        engine,
        member_id=ANY_EARLIEST_ID,
        email="any.earliest@n21.test",
        oauth_subject="n21-any-earliest-subject",
        created_at="1999-01-01T00:00:00+00",
    )
    _seed_member(
        engine,
        member_id=ANY_LATER_ID,
        email="any.later@n21.test",
        oauth_subject="n21-any-later-subject",
        created_at="2000-01-01T00:00:00+00",
    )
    admin_repo = PostgresAdminAuthRepository(sessionmaker(engine))

    session = admin_repo.find_any_active_dashboard_admin()

    assert session is not None
    assert session.member_id == str(ANY_EARLIEST_ID)
    assert session.email == "any.earliest@n21.test"


def test_find_any_active_dashboard_admin_skips_disqualified_even_when_earliest(engine):
    """전역 최소가 자격 미달(비-admin·suspended·withdrawn)이면 건너뛰고 자격 있는 다음을 뽑는다.

    미달 행 셋을 1999로(전역 최소), 자격 행 하나를 2000으로 심는다. 어댑터 WHERE의
    is_platform_admin / status / withdrawn_at 중 하나라도 지우면 대응하는 1999 행이 최소로
    올라와 빨개진다.
    """
    _seed_member(
        engine,
        member_id=ANY_DISQ_NON_ADMIN_ID,
        email="any.disq.nonadmin@n21.test",
        oauth_subject="n21-any-disq-nonadmin-subject",
        is_platform_admin=False,
        created_at="1999-01-01T00:00:00+00",
    )
    _seed_member(
        engine,
        member_id=ANY_DISQ_SUSPENDED_ID,
        email="any.disq.suspended@n21.test",
        oauth_subject="n21-any-disq-suspended-subject",
        status="suspended",
        created_at="1999-01-02T00:00:00+00",
    )
    _seed_member(
        engine,
        member_id=ANY_DISQ_WITHDRAWN_ID,
        email="any.disq.withdrawn@n21.test",
        oauth_subject="n21-any-disq-withdrawn-subject",
        withdrawn_at="2010-01-01T00:00:00+00",
        created_at="1999-01-03T00:00:00+00",
    )
    _seed_member(
        engine,
        member_id=ANY_QUALIFIED_ID,
        email="any.qualified@n21.test",
        oauth_subject="n21-any-qualified-subject",
        created_at="2000-01-01T00:00:00+00",
    )
    admin_repo = PostgresAdminAuthRepository(sessionmaker(engine))

    session = admin_repo.find_any_active_dashboard_admin()

    assert session is not None
    assert session.member_id == str(ANY_QUALIFIED_ID)
    assert session.email == "any.qualified@n21.test"
