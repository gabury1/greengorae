from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker
from uuid6 import uuid7

from app.common.dependencies import (
    get_archive_dashboard_membership_usecase,
    get_create_dashboard_membership_usecase,
    get_dashboard_admin_session,
    get_dashboard_user_usecase,
    get_list_dashboard_memberships_usecase,
    get_list_dashboard_members_usecase,
    get_suspend_dashboard_member_usecase,
    get_transfer_store_owner_usecase,
    get_update_dashboard_membership_usecase,
    get_update_dashboard_member_usecase,
)
from app.common.error.error_handler import register_error_handlers
from app.core.adapters.inbound.dashboard_router import dashboard_router
from app.core.adapters.outbound.persistence.repositories.postgres_member_repository import (
    PostgresMemberRepository,
)
from app.core.adapters.outbound.persistence.repositories.postgres_membership_repository import (
    PostgresMembershipRepository,
)
from app.core.adapters.outbound.persistence.sqlalchemy_unit_of_work import SqlAlchemyUnitOfWork
from app.core.adapters.outbound.persistence.queries.postgres_member_queries import PostgresMemberQueries
from app.core.adapters.outbound.persistence.queries.postgres_membership_queries import (
    PostgresMembershipQueries,
)
from app.core.adapters.outbound.persistence.queries.postgres_session_queries import PostgresSessionQueries
from app.core.application.member import (
    GetMemberUsecase,
    ListMembersUsecase,
    SuspendMemberUsecase,
    UpdateMemberUsecase,
)
from app.core.application.membership import (
    ArchiveMembershipUsecase,
    CreateMembershipUsecase,
    ListMembershipsUsecase,
    TransferStoreOwnerUsecase,
    UpdateMembershipUsecase,
)
from app.core.domain.models.member.enums.store_role import StoreRole
from app.core.domain.services.membership.membership_grant_service import MembershipGrantService
from app.core.ports.external.dashboard_auth import DashboardSession
from app.core.domain.services.membership.membership_rules_service import MembershipRulesService

from tests.integration.conftest import make_integration_engine


from tests.integration.conftest import DB_URL

ADMIN_ID = UUID("10000000-0000-7000-8000-000000000001")
OWNER_ID = UUID("10000000-0000-7000-8000-000000000002")
MANAGER_ID = UUID("10000000-0000-7000-8000-000000000003")
EXTRA_ID = UUID("10000000-0000-7000-8000-000000000004")
STORE_ID = UUID("20000000-0000-7000-8000-000000000001")
STORE_2_ID = UUID("20000000-0000-7000-8000-000000000002")
OWNER_MEMBERSHIP_ID = UUID("30000000-0000-7000-8000-000000000001")
MANAGER_MEMBERSHIP_ID = UUID("30000000-0000-7000-8000-000000000002")


def _make_engine():
    return make_integration_engine(DB_URL, required_tables={"memberships": ""})


def _cleanup(engine):
    ids = [ADMIN_ID, OWNER_ID, MANAGER_ID, EXTRA_ID]
    store_ids = [STORE_ID, STORE_2_ID]
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                delete from memberships
                where member_id = any(:ids)
                   or store_id = any(:store_ids)
                   or member_id in (
                       select id from members where email like '%.tg194@example.com'
                   )
                """
            ),
            {"ids": ids, "store_ids": store_ids},
        )
        conn.execute(text("delete from stores where id = any(:store_ids)"), {"store_ids": store_ids})
        conn.execute(
            text("delete from members where id = any(:ids) or email like '%.tg194@example.com'"),
            {"ids": ids},
        )


def _seed_base(engine):
    with engine.begin() as conn:
        for member_id, email, name, is_admin in [
            (ADMIN_ID, "admin.tg194@example.com", "Admin", True),
            (OWNER_ID, "owner.tg194@example.com", "Owner", False),
            (MANAGER_ID, "manager.tg194@example.com", "Manager", False),
            (EXTRA_ID, "extra.tg194@example.com", "Extra", False),
        ]:
            conn.execute(
                text(
                    """
                    insert into members (
                        id, email, name, oauth_provider, oauth_subject,
                        is_platform_admin, status, withdrawn_at
                    )
                    values (:id, :email, :name, 'google', :subject, :is_admin, 'active', null)
                    """
                ),
                {
                    "id": member_id,
                    "email": email,
                    "name": name,
                    "subject": f"tg194:{member_id}",
                    "is_admin": is_admin,
                },
            )
        for store_id, name in [(STORE_ID, "TG194 매장"), (STORE_2_ID, "TG194 두번째")]:
            conn.execute(
                text(
                    """
                    insert into stores (id, name, address, region, store_type, status)
                    values (:id, :name, '', '', 'CAFE', 'ACTIVE')
                    """
                ),
                {"id": store_id, "name": name},
            )


def _build_client(engine) -> TestClient:
    session_factory = sessionmaker(engine)
    membership_repo = PostgresMembershipRepository(session_factory, MembershipRulesService())
    # 부여 규칙(신규·멱등·재활성·승격)의 정본. 부여·owner 이전 둘이 같은 인스턴스를 나눠 쓴다.
    grant_service = MembershipGrantService(membership_repo)
    # NOTE **아래 유즈케이스들은 `UnitOfWork` 를 받지 않는다.** 부여·owner 이전은 호출당
    #    쓰기가 하나뿐이라 경계를 걷었다. 여기 HTTP 갈래도 전부 성공 경로여서, 경계가
    #    있든 없든 결과가 같다 — 그래서 이 파일은 원자성을 재지 못한다.
    #    "find_by 와 뒤따르는 create/update 가 한 트랜잭션인가" 를 실제로 재는 것은 파일
    #    맨 아래 `test_grant_assembly_is_one_lump_…` 하나이고, 그쪽은 조립을 직접 태운다.
    user_repo = PostgresMemberRepository(session_factory, MembershipRulesService())
    # 매장을 조인한 투영(목록·소속)은 조회 구현이 가진다 — 정본과 같은 session_factory를 공유한다.
    member_queries = PostgresMemberQueries(session_factory)
    membership_queries = PostgresMembershipQueries(session_factory)
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(dashboard_router, prefix="/api/v1")
    app.dependency_overrides[get_dashboard_admin_session] = lambda: DashboardSession(
        member_id=str(ADMIN_ID),
        email="admin.tg194@example.com",
        is_platform_admin=True,
    )
    app.dependency_overrides[get_list_dashboard_members_usecase] = lambda: ListMembersUsecase(member_queries)
    app.dependency_overrides[get_dashboard_user_usecase] = lambda: GetMemberUsecase(
        user_repo, membership_queries
    )
    app.dependency_overrides[get_update_dashboard_member_usecase] = lambda: UpdateMemberUsecase(
        user_repo, membership_queries
    )
    app.dependency_overrides[get_suspend_dashboard_member_usecase] = lambda: SuspendMemberUsecase(
        user_repo, membership_queries
    )
    app.dependency_overrides[get_list_dashboard_memberships_usecase] = lambda: ListMembershipsUsecase(
        user_repo, membership_queries
    )
    app.dependency_overrides[get_create_dashboard_membership_usecase] = lambda: CreateMembershipUsecase(
        grant_service, membership_queries
    )
    app.dependency_overrides[get_update_dashboard_membership_usecase] = lambda: UpdateMembershipUsecase(
        membership_repo, membership_queries
    )
    app.dependency_overrides[get_archive_dashboard_membership_usecase] = lambda: ArchiveMembershipUsecase(
        membership_repo, membership_queries
    )
    app.dependency_overrides[get_transfer_store_owner_usecase] = lambda: TransferStoreOwnerUsecase(
        grant_service, membership_queries
    )
    return TestClient(app)


@pytest.fixture()
def db_client():
    engine = _make_engine()
    _cleanup(engine)
    _seed_base(engine)
    client = _build_client(engine)
    yield client, engine
    _cleanup(engine)
    engine.dispose()


def test_create_archive_reactivate_membership_uses_same_row(db_client):
    client, engine = db_client

    create_res = client.post(
        f"/api/v1/dashboard/users/{MANAGER_ID}/memberships",
        json={"store_id": str(STORE_ID), "store_role": "staff"},
    )
    assert create_res.status_code == 200, create_res.text
    membership_id = create_res.json()["data"]["id"]

    archive_res = client.delete(f"/api/v1/dashboard/users/{MANAGER_ID}/memberships/{membership_id}")
    assert archive_res.status_code == 200, archive_res.text
    assert archive_res.json()["data"]["status"] == "archived"

    reactivate_res = client.post(
        f"/api/v1/dashboard/users/{MANAGER_ID}/memberships",
        json={"store_id": str(STORE_ID), "store_role": "manager"},
    )
    assert reactivate_res.status_code == 200, reactivate_res.text
    assert reactivate_res.json()["data"]["id"] == membership_id
    assert reactivate_res.json()["data"]["status"] == "active"
    assert reactivate_res.json()["data"]["store_role"] == "manager"

    with engine.connect() as conn:
        count = conn.execute(
            text("select count(*) from memberships where member_id = :member_id and store_id = :store_id"),
            {"member_id": MANAGER_ID, "store_id": STORE_ID},
        ).scalar_one()
    assert count == 1


def test_archiving_an_already_archived_membership_is_still_200(db_client):
    """소속 DELETE 는 **멱등**이다 — 두 번 보내도 둘 다 200 이고, 두 번째는 전이가 없다.

    `Membership.archive` 는 이미 보관된 소속을 MEMBERSHIP_CONFLICT 로 거부하는데, 구
    구현(화이트리스트 UPDATE)은 200 이었다. `Membership.change` 가 값이 실제로 달라질 때만
    전이 메서드를 부르는 것이 그 계약을 잇고, 그 필터를 걷으면 여기가 409 로 빨개진다.
    2026-08-07 갈래를 엔티티로 옮기기 전까지 이 계약을 재는 그물이 아무 층에도 없었다.

    남은 창도 함께 못박는다: 전이가 없어도 U 의 통짜 UPDATE 는 발행되므로 `updated_at` 은
    오른다(구 동작 그대로, `updated_at=func.now()`).
    """
    client, engine = db_client
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into memberships (id, member_id, store_id, store_role, status)
                values (:id, :member_id, :store_id, 'staff', 'active')
                """
            ),
            {"id": MANAGER_MEMBERSHIP_ID, "member_id": MANAGER_ID, "store_id": STORE_ID},
        )

    def _row():
        with engine.connect() as conn:
            return (
                conn.execute(
                    text("select status, updated_at from memberships where id = :id"),
                    {"id": MANAGER_MEMBERSHIP_ID},
                )
                .mappings()
                .one()
            )

    first = client.delete(f"/api/v1/dashboard/users/{MANAGER_ID}/memberships/{MANAGER_MEMBERSHIP_ID}")
    assert first.status_code == 200, first.text
    assert first.json()["data"]["status"] == "archived"
    after_first = _row()

    second = client.delete(f"/api/v1/dashboard/users/{MANAGER_ID}/memberships/{MANAGER_MEMBERSHIP_ID}")
    assert second.status_code == 200, second.text
    assert second.json()["data"]["status"] == "archived"
    after_second = _row()

    assert (after_first["status"], after_second["status"]) == ("archived", "archived")
    assert after_second["updated_at"] > after_first["updated_at"]


def test_store_owner_put_adds_owner_without_demoting_existing_owner(db_client):
    client, engine = db_client
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into memberships (id, member_id, store_id, store_role, status)
                values
                    (:owner_membership, :owner_id, :store_id, 'owner', 'active'),
                    (:manager_membership, :manager_id, :store_id, 'manager', 'active')
                """
            ),
            {
                "owner_membership": OWNER_MEMBERSHIP_ID,
                "owner_id": OWNER_ID,
                "manager_membership": MANAGER_MEMBERSHIP_ID,
                "manager_id": MANAGER_ID,
                "store_id": STORE_ID,
            },
        )

    response = client.put(
        f"/api/v1/dashboard/stores/{STORE_ID}/owner",
        json={"member_id": str(MANAGER_ID)},
    )

    assert response.status_code == 200, response.text
    assert response.json()["data"]["owner"]["member_id"] == str(MANAGER_ID)
    assert response.json()["data"]["previous_owner"] is None
    with engine.connect() as conn:
        owner_count = conn.execute(
            text(
                """
                select count(*)
                from memberships
                where store_id = :store_id
                  and store_role = 'owner'
                  and status = 'active'
                """
            ),
            {"store_id": STORE_ID},
        ).scalar_one()
        previous_role = conn.execute(
            text("select store_role from memberships where id = :id"),
            {"id": OWNER_MEMBERSHIP_ID},
        ).scalar_one()
    assert owner_count == 2
    assert previous_role == "owner"


def test_store_owner_put_creates_the_membership_when_the_target_has_none(db_client):
    """`transfer_owner` 의 **신규 삽입** 갈래 — 대상에게 그 매장 소속이 없으면 만든다.

    2026-08-01 커버리지 실측에서 이 갈래(`Membership.grant` 팩토리 + `memberships` INSERT)에
    그물이 없었다. 위 `..._without_demoting_existing_owner` 는 대상이 이미 활성 소속을
    들고 있는 갈래만 밟는다. 엔티티 팩토리가 여기서 안 불리면 식별자·초기 상태 규칙이
    부여 경로와 갈리므로, 팩토리 호출 자체가 계약이다.
    (2026-08-02: 조립이 응용 헬퍼로, 2026-08-06 에 `MembershipGrantService` 로 올라가 부여·초대 소비가
     같은 코드를 타므로 그 드리프트 창 자체가 좁아졌다. 이 그물은 그대로 둔다 — 갈래는 남는다.)
    """
    client, engine = db_client
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into memberships (id, member_id, store_id, store_role, status)
                values (:id, :member_id, :store_id, 'owner', 'active')
                """
            ),
            {"id": OWNER_MEMBERSHIP_ID, "member_id": OWNER_ID, "store_id": STORE_ID},
        )

    response = client.put(
        f"/api/v1/dashboard/stores/{STORE_ID}/owner",
        json={"member_id": str(EXTRA_ID)},
    )

    assert response.status_code == 200, response.text
    assert response.json()["data"]["owner"]["member_id"] == str(EXTRA_ID)
    with engine.connect() as conn:
        row = (
            conn.execute(
                text(
                    """
                    select id, store_role, status, created_at, updated_at
                    from memberships
                    where member_id = :member_id and store_id = :store_id
                    """
                ),
                {"member_id": EXTRA_ID, "store_id": STORE_ID},
            )
            .mappings()
            .one()
        )
    assert (row["store_role"], row["status"]) == ("owner", "active")
    # 새 행이지 기존 행 재사용이 아니다.
    assert row["id"] not in (OWNER_MEMBERSHIP_ID, MANAGER_MEMBERSHIP_ID)
    # 정본 C(`PostgresMembershipRepository.create`)가 시각 둘을 안 적어 `server_default now()`
    # 가 채운다 — 컬럼을 엔티티 값으로 옮기면 여기가 아니라 `_CANON_CRUD_ADAPTERS` 래칫이
    # 먼저 빨개진다(2026-08-02 전에는 `insert_membership` + `_ATOMIC_CREATE_SLOTS` 였다).
    assert row["created_at"] is not None
    assert row["updated_at"] is not None


def test_store_owner_put_reactivates_an_archived_membership(db_client):
    """`transfer_owner` 의 **재활성** 갈래 — 보관된 소속이 있으면 되살려 owner 로 올린다.

    새 행을 만들면 `uq_memberships_member_id_store_id` 로 죽으므로 이 분기가 있어야 한다.
    순서도 계약이다 — `change_role` 이 보관된 소속을 거부하니 되살리기가 먼저다.
    2026-08-01 커버리지 실측에서 이 갈래에도 그물이 없었다.
    """
    client, engine = db_client
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into memberships (id, member_id, store_id, store_role, status)
                values
                    (:owner_membership, :owner_id, :store_id, 'owner', 'active'),
                    (:manager_membership, :manager_id, :store_id, 'staff', 'archived')
                """
            ),
            {
                "owner_membership": OWNER_MEMBERSHIP_ID,
                "owner_id": OWNER_ID,
                "manager_membership": MANAGER_MEMBERSHIP_ID,
                "manager_id": MANAGER_ID,
                "store_id": STORE_ID,
            },
        )

    response = client.put(
        f"/api/v1/dashboard/stores/{STORE_ID}/owner",
        json={"member_id": str(MANAGER_ID)},
    )

    assert response.status_code == 200, response.text
    assert response.json()["data"]["owner"]["id"] == str(MANAGER_MEMBERSHIP_ID)
    with engine.connect() as conn:
        rows = (
            conn.execute(
                text("select id, store_role, status from memberships where store_id = :store_id"),
                {"store_id": STORE_ID},
            )
            .mappings()
            .all()
        )
    by_id = {row["id"]: (row["store_role"], row["status"]) for row in rows}
    # 행이 늘지 않았다 — 되살렸지 새로 만들지 않았다.
    assert len(rows) == 2
    assert by_id[MANAGER_MEMBERSHIP_ID] == ("owner", "active")


def test_patch_membership_of_another_member_is_404_and_writes_nothing(db_client):
    """`member_id` 경계는 **락 술어**에 함께 걸린다 — 남의 소속은 잠기지도 않는다.

    저장소가 행을 읽고 파이썬으로 `member_id` 를 비교하면 그 사이가 TOCTOU 창이다.
    2026-08-01 커버리지 실측에서 이 404 갈래(정본 U 의 `locked is None`)에 그물이 없었다.
    """
    client, engine = db_client
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into memberships (id, member_id, store_id, store_role, status)
                values (:id, :member_id, :store_id, 'staff', 'active')
                """
            ),
            {"id": MANAGER_MEMBERSHIP_ID, "member_id": MANAGER_ID, "store_id": STORE_ID},
        )

    # 소속은 MANAGER 의 것인데 경로의 회원은 OWNER 다.
    response = client.patch(
        f"/api/v1/dashboard/users/{OWNER_ID}/memberships/{MANAGER_MEMBERSHIP_ID}",
        json={"store_role": "owner"},
    )

    assert response.status_code == 404
    assert response.json()["code"] == "MEMBERSHIP_NOT_FOUND"
    with engine.connect() as conn:
        role = conn.execute(
            text("select store_role from memberships where id = :id"),
            {"id": MANAGER_MEMBERSHIP_ID},
        ).scalar_one()
    assert role == "staff"


def test_last_owner_archive_is_blocked(db_client):
    client, engine = db_client
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into memberships (id, member_id, store_id, store_role, status)
                values (:id, :member_id, :store_id, 'owner', 'active')
                """
            ),
            {"id": OWNER_MEMBERSHIP_ID, "member_id": OWNER_ID, "store_id": STORE_ID},
        )

    response = client.delete(f"/api/v1/dashboard/users/{OWNER_ID}/memberships/{OWNER_MEMBERSHIP_ID}")

    assert response.status_code == 409
    assert response.json()["code"] == "LAST_OWNER_FORBIDDEN"


def test_suspend_member_soft_deletes_without_physical_delete(db_client):
    """정지는 행을 남기되 `withdrawn_at`을 건드리지 않는다.

    전에는 정지가 `withdrawn_at`도 함께 찍어 **정지와 탈퇴가 같은 값으로 저장**됐다. 그 탓에
    "탈퇴자 이메일은 재사용 허용"(`_ensure_email_available`)이 정지된 회원에게도 걸려,
    정지 회원의 이메일을 남이 가져갈 수 있었다. 이제 전이는 `Member.suspend()`가 지고,
    `withdrawn_at`은 `withdraw()`만 찍는다.
    """
    client, engine = db_client

    response = client.delete(f"/api/v1/dashboard/users/{EXTRA_ID}")

    assert response.status_code == 200, response.text
    assert response.json()["data"]["status"] == "suspended"
    with engine.connect() as conn:
        row = (
            conn.execute(
                text("select status, withdrawn_at from members where id = :id"),
                {"id": EXTRA_ID},
            )
            .mappings()
            .first()
        )
    assert row is not None
    assert row["status"] == "suspended"
    assert row["withdrawn_at"] is None


def test_suspending_an_already_suspended_member_is_rejected(db_client):
    """같은 상태로 다시 가는 것은 전이가 아니다 — 엔티티가 거부한다.

    전에는 판정이 아무 데도 없어서 두 번 눌러도 그냥 통과했고, `updated_at`만 갱신됐다.
    """
    client, _ = db_client

    first = client.delete(f"/api/v1/dashboard/users/{EXTRA_ID}")
    assert first.status_code == 200, first.text

    second = client.delete(f"/api/v1/dashboard/users/{EXTRA_ID}")
    assert second.status_code == 409, second.text
    assert second.json()["code"] == "MEMBER_STATUS_TRANSITION_FORBIDDEN"


def test_patch_status_suspended_does_not_touch_withdrawn_at(db_client):
    """PATCH 로 정지시켜도 `withdrawn_at` 은 그대로다 — 정지와 탈퇴는 다른 것이다.

    전에는 이 경로가 `withdrawn_at` 을 함께 찍어 정지와 탈퇴가 같은 값으로 저장됐다. 그러면
    "탈퇴자 이메일은 재사용 허용"이 정지 회원에게도 걸린다. 이제 상태 전이는 엔티티가 지고,
    `withdrawn_at` 은 `withdraw()` 만 찍는다.
    """
    client, engine = db_client

    response = client.patch(
        f"/api/v1/dashboard/users/{EXTRA_ID}",
        json={"status": "suspended"},
    )

    assert response.status_code == 200, response.text
    assert response.json()["data"]["status"] == "suspended"
    with engine.connect() as conn:
        row = (
            conn.execute(
                text("select status, withdrawn_at from members where id = :id"),
                {"id": EXTRA_ID},
            )
            .mappings()
            .first()
        )
    assert row["status"] == "suspended"
    assert row["withdrawn_at"] is None


def test_suspend_then_reactivate_clears_withdrawn_at_and_restores_auth_context(db_client):
    client, engine = db_client
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into memberships (id, member_id, store_id, store_role, status)
                values (:id, :member_id, :store_id, 'staff', 'active')
                """
            ),
            {"id": MANAGER_MEMBERSHIP_ID, "member_id": MANAGER_ID, "store_id": STORE_ID},
        )

    suspend_res = client.delete(f"/api/v1/dashboard/users/{MANAGER_ID}")
    assert suspend_res.status_code == 200, suspend_res.text
    _auth_engine = create_engine(DB_URL)
    auth_repo = PostgresSessionQueries(sessionmaker(_auth_engine))
    try:
        assert auth_repo.find_first_store_session_context(MANAGER_ID) is None

        reactivate_res = client.patch(
            f"/api/v1/dashboard/users/{MANAGER_ID}",
            json={"status": "active"},
        )
        assert reactivate_res.status_code == 200, reactivate_res.text
        assert reactivate_res.json()["data"]["status"] == "active"
        assert reactivate_res.json()["data"]["withdrawn_at"] is None
        context = auth_repo.find_first_store_session_context(MANAGER_ID)
    finally:
        _auth_engine.dispose()
    assert context is not None
    assert context.member.id == MANAGER_ID


def test_self_suspend_is_blocked(db_client):
    client, _engine = db_client

    response = client.delete(f"/api/v1/dashboard/users/{ADMIN_ID}")

    assert response.status_code == 403
    assert response.json()["code"] == "SELF_LOCKOUT_FORBIDDEN"


def test_patch_self_platform_admin_demotion_is_blocked_through_dto(db_client):
    # 라우터의 req.model_dump(exclude_unset=True) → _would_self_lockout("is_platform_admin") 계약을
    # DTO 필드명째로 건너는 유일한 커버. 필드명이나 model_dump 인자가 바뀌면 가드가 조용히 꺼진다.
    client, engine = db_client

    response = client.patch(
        f"/api/v1/dashboard/users/{ADMIN_ID}",
        json={"is_platform_admin": False},
    )

    assert response.status_code == 403
    assert response.json()["code"] == "SELF_LOCKOUT_FORBIDDEN"
    # 가드가 저장소에 닿기 전에 막았는지 확인 — 관리자 권한이 DB에 그대로 남아야 한다.
    with engine.connect() as conn:
        still_admin = conn.execute(
            text("select is_platform_admin from members where id = :id"),
            {"id": ADMIN_ID},
        ).scalar_one()
    assert still_admin is True


def test_patch_self_status_suspended_is_blocked_through_dto(db_client):
    # DELETE 경로(test_self_suspend_is_blocked)와 달리 PATCH status는 UpdateUserUsecase를
    # 거쳐 fields={"status":"suspended"}로 _would_self_lockout에 닿는다. 두 층을 잇는 커버.
    client, engine = db_client

    response = client.patch(
        f"/api/v1/dashboard/users/{ADMIN_ID}",
        json={"status": "suspended"},
    )

    assert response.status_code == 403
    assert response.json()["code"] == "SELF_LOCKOUT_FORBIDDEN"
    with engine.connect() as conn:
        row = (
            conn.execute(
                text("select status, withdrawn_at from members where id = :id"),
                {"id": ADMIN_ID},
            )
            .mappings()
            .first()
        )
    assert row["status"] == "active"
    assert row["withdrawn_at"] is None


def test_last_owner_suspend_is_blocked(db_client):
    client, engine = db_client
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into memberships (id, member_id, store_id, store_role, status)
                values (:id, :member_id, :store_id, 'owner', 'active')
                """
            ),
            {"id": OWNER_MEMBERSHIP_ID, "member_id": OWNER_ID, "store_id": STORE_ID},
        )

    response = client.delete(f"/api/v1/dashboard/users/{OWNER_ID}")

    assert response.status_code == 409
    assert response.json()["code"] == "LAST_OWNER_FORBIDDEN"


def _seed_suspended_sole_owner(engine) -> None:
    """OWNER 를 **이미 정지된** 회원으로 만들고, 그 매장의 유일한 owner 소속을 준다.

    도달 가능한 상태다 — `dev_seed` / `scripts/seed-live.sh` 가 raw INSERT 로 바로 만들고,
    운영에서도 다른 owner 가 탈퇴(`withdrawn_at`)해 `usable_member` 에서 빠지면 남는다.
    """
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into memberships (id, member_id, store_id, store_role, status)
                values (:id, :member_id, :store_id, 'owner', 'active')
                """
            ),
            {"id": OWNER_MEMBERSHIP_ID, "member_id": OWNER_ID, "store_id": STORE_ID},
        )
        conn.execute(
            text("update members set status = 'suspended' where id = :id"),
            {"id": OWNER_ID},
        )


def test_suspended_last_owner_patch_is_transition_forbidden_not_last_owner(db_client):
    """**정지 전이 가드가 마지막-owner 가드보다 먼저다.** wire `code` 가 그 순서를 드러낸다.

    구 `postgres_admin_member_repository.update_member` 는
    `ensure_member_not_last_owner` 를 `member.suspend()` **앞에서** 불러 이 입력에
    `LAST_OWNER_FORBIDDEN` 을 냈다. 정본 U 는 (3) mutate → (4) 저장 시점 불변식
    순서고, ④는 before/after 스냅샷을 비교해야 하므로 mutate 앞으로 끌 수 없다.
    근거 셋은 `postgres_member_repository._ensure_save_invariants` ②에 적혀 있다 —
    요지는 이 회원이 **이미 정지 상태**라 다시 정지해도 활성 owner 수가 줄지 않는다는 것.

    전건 초록인 채로 계약이 바뀌는 것을 막는 그물이다(블로커① 과 같은 구멍이었다).
    """
    client, engine = db_client
    _seed_suspended_sole_owner(engine)

    response = client.patch(
        f"/api/v1/dashboard/users/{OWNER_ID}",
        json={"status": "suspended"},
    )

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "MEMBER_STATUS_TRANSITION_FORBIDDEN"
    with engine.connect() as conn:
        row = (
            conn.execute(
                text("select status, withdrawn_at from members where id = :id"),
                {"id": OWNER_ID},
            )
            .mappings()
            .first()
        )
    assert row["status"] == "suspended"
    assert row["withdrawn_at"] is None


def test_suspended_last_owner_delete_is_transition_forbidden_not_last_owner(db_client):
    """DELETE(=정지)도 같은 교차를 같은 code 로 지난다 — 두 엔드포인트가 갈리지 않는다.

    PATCH 는 `Member.change` 를 거치고 DELETE 는
    `SuspendMemberUsecase` 의 `entity.suspend(now=…)` 한 줄을 거치는데, 둘 다 정본 U 의
    같은 (3)→(4) 순서를 탄다. 한쪽만 재면 다른 쪽이 조용히 갈릴 수 있다.
    """
    client, engine = db_client
    _seed_suspended_sole_owner(engine)

    response = client.delete(f"/api/v1/dashboard/users/{OWNER_ID}")

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "MEMBER_STATUS_TRANSITION_FORBIDDEN"
    with engine.connect() as conn:
        status = conn.execute(
            text("select status from members where id = :id"),
            {"id": OWNER_ID},
        ).scalar_one()
    assert status == "suspended"


def test_member_patch_keeps_created_at_of_the_stored_row(db_client):
    """PATCH 는 `created_at` 을 **저장된 값 그대로** 되쓴다 — DB 시계로 리셋하지 않는다.

    정본 U 의 통짜 UPDATE 는 식별자를 뺀 전 컬럼을 적으므로 `created_at` 도 `.values()` 에
    들어간다. 값의 출처가 엔티티가 아니라 `func.now()` 로 바뀌면 **회원을 고칠 때마다
    가입 시각이 리셋**되고, `postgres_member_queries.list_members` 의
    `created_at desc, id desc` 정렬이 뒤집힌다.

    드리프트 래칫(`tests/unit/test_orm_conventions.py`)은 **컬럼 유무만** 본다 —
    `created_at=func.now()` 로 바꿔도 키가 그대로라 초록이다. *어느 시계에서 왔는가*를
    재는 것은 이 테스트뿐이다(2026-08-01 뮤테이션 실측).
    """
    client, engine = db_client
    seeded_created_at = datetime(2020, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
    with engine.begin() as conn:
        conn.execute(
            text("update members set created_at = :ts, updated_at = :ts where id = :id"),
            {"ts": seeded_created_at, "id": MANAGER_ID},
        )

    response = client.patch(f"/api/v1/dashboard/users/{MANAGER_ID}", json={"name": "이름 바꿈"})

    assert response.status_code == 200, response.text
    with engine.connect() as conn:
        row = (
            conn.execute(
                text("select name, created_at, updated_at from members where id = :id"),
                {"id": MANAGER_ID},
            )
            .mappings()
            .first()
        )
    # 쓰기가 실제로 일어났다는 증거 — 없으면 아래 created_at 단언이 공회전한다.
    assert row["name"] == "이름 바꿈"
    assert row["updated_at"] > seeded_created_at
    assert row["created_at"] == seeded_created_at


def test_suspend_owner_is_allowed_when_store_has_another_active_owner(db_client):
    client, engine = db_client
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into memberships (id, member_id, store_id, store_role, status)
                values
                    (:owner_membership, :owner_id, :store_id, 'owner', 'active'),
                    (:manager_membership, :manager_id, :store_id, 'owner', 'active')
                """
            ),
            {
                "owner_membership": OWNER_MEMBERSHIP_ID,
                "owner_id": OWNER_ID,
                "manager_membership": MANAGER_MEMBERSHIP_ID,
                "manager_id": MANAGER_ID,
                "store_id": STORE_ID,
            },
        )

    response = client.delete(f"/api/v1/dashboard/users/{OWNER_ID}")

    assert response.status_code == 200, response.text
    assert response.json()["data"]["status"] == "suspended"
    with engine.connect() as conn:
        active_owner_ids = (
            conn.execute(
                text(
                    """
                select mship.member_id
                from memberships mship
                join members m on m.id = mship.member_id
                where mship.store_id = :store_id
                  and mship.store_role = 'owner'
                  and mship.status = 'active'
                  and m.status = 'active'
                  and m.withdrawn_at is null
                order by mship.member_id::text
                """
                ),
                {"store_id": STORE_ID},
            )
            .scalars()
            .all()
        )
    assert active_owner_ids == [MANAGER_ID]


def test_active_member_can_be_added_to_second_store(db_client):
    """한 회원이 여러 매장에 동시에 active 일 수 있다.

    다점포 점주·겸직이 정상 운영이라 소속 개수를 막지 않는다. 매장별 중복 행만
    DB의 `uq_memberships_member_id_store_id`가 막는다.
    """
    client, engine = db_client
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into memberships (id, member_id, store_id, store_role, status)
                values (:id, :member_id, :store_id, 'staff', 'active')
                """
            ),
            {"id": MANAGER_MEMBERSHIP_ID, "member_id": MANAGER_ID, "store_id": STORE_ID},
        )

    response = client.post(
        f"/api/v1/dashboard/users/{MANAGER_ID}/memberships",
        json={"store_id": str(STORE_2_ID), "store_role": "staff"},
    )

    assert response.status_code == 200, response.text
    # 기존 매장 소속이 밀려나지 않고 둘 다 active 로 남는지까지 확인한다.
    with engine.begin() as conn:
        active_store_ids = {
            str(row[0])
            for row in conn.execute(
                text("select store_id from memberships where member_id = :member_id and status = 'active'"),
                {"member_id": MANAGER_ID},
            )
        }
    assert active_store_ids == {str(STORE_ID), str(STORE_2_ID)}


def test_active_membership_post_with_a_different_role_overwrites_it(db_client):
    """같은 역할이면 멱등(쓰기 없음), 다른 역할이면 **덮어쓴다**.

    2026-08-06 까지 뒤쪽은 `ACTIVE_MEMBERSHIP_ROLE_CONFLICT`(409)였다. 그 규칙의 뜻이
    "역할 변경은 PATCH 로 가라"는 안내였는데 두 창구가 같은 권한이라 막아서 지키는 것이
    없었다(백로그 Q · `MembershipGrantService.grant` 의 TODO).

    멱등 쪽이 **쓰기를 안 한다**는 것은 반환된 id 가 같은 행이라는 것으로 잰다.
    """
    client, engine = db_client
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into memberships (id, member_id, store_id, store_role, status)
                values (:id, :member_id, :store_id, 'staff', 'active')
                """
            ),
            {"id": MANAGER_MEMBERSHIP_ID, "member_id": MANAGER_ID, "store_id": STORE_ID},
        )

    same_role = client.post(
        f"/api/v1/dashboard/users/{MANAGER_ID}/memberships",
        json={"store_id": str(STORE_ID), "store_role": "staff"},
    )
    conflict = client.post(
        f"/api/v1/dashboard/users/{MANAGER_ID}/memberships",
        json={"store_id": str(STORE_ID), "store_role": "manager"},
    )

    assert same_role.status_code == 200, same_role.text
    assert same_role.json()["data"]["id"] == str(MANAGER_MEMBERSHIP_ID)
    assert conflict.status_code == 200, conflict.text
    # 같은 행을 덮어쓴다 — 새 소속을 만들지 않는다((회원, 매장) 유니크가 그것도 막는다).
    assert conflict.json()["data"]["id"] == str(MANAGER_MEMBERSHIP_ID)
    with engine.connect() as conn:
        role = conn.execute(
            text("select store_role from memberships where id = :id"),
            {"id": MANAGER_MEMBERSHIP_ID},
        ).scalar_one()
    assert role == "manager"


@pytest.mark.parametrize(
    ("seed_role", "seed_status", "body", "expected_role", "expected_status"),
    [
        ("staff", "archived", {"store_role": "manager"}, "manager", "archived"),
        ("owner", "archived", {"store_role": "manager"}, "manager", "archived"),
        ("owner", "archived", {"store_role": "staff"}, "staff", "archived"),
        (
            "staff",
            "archived",
            {"store_role": "manager", "status": "archived"},
            "manager",
            "archived",
        ),
    ],
)
def test_patch_archived_membership_still_changes_the_role(
    db_client, seed_role, seed_status, body, expected_role, expected_status
):
    """보관된 소속의 **역할 변경은 200 이고 행이 실제로 바뀐다.**

    구현은 `store_role`·`status` 화이트리스트 UPDATE 라 상태를 보지 않고 역할을 찍었다.
    엔티티 `Membership.change_role` 은 보관된 소속을 거부하므로, PATCH 갈래
    (`Membership.change`)가 "살아 있는 동안 옮긴다"를 **최종 상태가 보관인 요청에도**
    적용해야 그 계약이 남는다. 2026-08-01 라이브 Postgres 차분 스윕에서 이 네 조합만
    200 → 409 로 갈렸고, 그때 PATCH .../memberships/{id} 를 거는 통합 그물이 하나도
    없었다(이 파일에 DELETE·POST 만 있었다).
    """
    client, engine = db_client
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into memberships (id, member_id, store_id, store_role, status)
                values (:id, :member_id, :store_id, :role, :status)
                """
            ),
            {
                "id": MANAGER_MEMBERSHIP_ID,
                "member_id": MANAGER_ID,
                "store_id": STORE_ID,
                "role": seed_role,
                "status": seed_status,
            },
        )

    response = client.patch(
        f"/api/v1/dashboard/users/{MANAGER_ID}/memberships/{MANAGER_MEMBERSHIP_ID}",
        json=body,
    )

    assert response.status_code == 200, response.text
    assert response.json()["data"]["store_role"] == expected_role
    assert response.json()["data"]["status"] == expected_status
    # 응답만 보면 투영이 거짓말해도 통과한다 — 행을 직접 센다.
    with engine.connect() as conn:
        row = (
            conn.execute(
                text("select store_role, status from memberships where id = :id"),
                {"id": MANAGER_MEMBERSHIP_ID},
            )
            .mappings()
            .one()
        )
    assert (row["store_role"], row["status"]) == (expected_role, expected_status)


def test_patch_archived_membership_to_active_reactivates_and_moves_the_role(db_client):
    """같은 자리의 반대 방향 — 되살리기 요청은 여전히 활성으로 남는다.

    위 네 조합의 임시 되살리기(③이 되돌린다)와 진짜 되살리기(되돌리지 않는다)가 갈리는
    지점이라, 고침이 반대쪽을 덮지 않았음을 함께 잰다.
    """
    client, engine = db_client
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into memberships (id, member_id, store_id, store_role, status)
                values (:id, :member_id, :store_id, 'staff', 'archived')
                """
            ),
            {"id": MANAGER_MEMBERSHIP_ID, "member_id": MANAGER_ID, "store_id": STORE_ID},
        )

    response = client.patch(
        f"/api/v1/dashboard/users/{MANAGER_ID}/memberships/{MANAGER_MEMBERSHIP_ID}",
        json={"store_role": "manager", "status": "active"},
    )

    assert response.status_code == 200, response.text
    with engine.connect() as conn:
        row = (
            conn.execute(
                text("select store_role, status from memberships where id = :id"),
                {"id": MANAGER_MEMBERSHIP_ID},
            )
            .mappings()
            .one()
        )
    assert (row["store_role"], row["status"]) == ("manager", "active")


def test_create_owner_membership_allows_multiple_active_owners(db_client):
    client, engine = db_client
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into memberships (id, member_id, store_id, store_role, status)
                values (:id, :member_id, :store_id, 'owner', 'active')
                """
            ),
            {"id": OWNER_MEMBERSHIP_ID, "member_id": OWNER_ID, "store_id": STORE_ID},
        )

    response = client.post(
        f"/api/v1/dashboard/users/{MANAGER_ID}/memberships",
        json={"store_id": str(STORE_ID), "store_role": "owner"},
    )

    assert response.status_code == 200, response.text
    assert response.json()["data"]["store_role"] == "owner"
    with engine.connect() as conn:
        owner_count = conn.execute(
            text(
                """
                select count(*)
                from memberships
                where store_id = :store_id
                  and store_role = 'owner'
                  and status = 'active'
                """
            ),
            {"store_id": STORE_ID},
        ).scalar_one()
    assert owner_count == 2


def test_list_users_batches_membership_query(db_client):
    _client, engine = db_client
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into memberships (id, member_id, store_id, store_role, status)
                values
                    (:owner_membership, :owner_id, :store_id, 'staff', 'active'),
                    (:manager_membership, :manager_id, :store_id, 'staff', 'active')
                """
            ),
            {
                "owner_membership": OWNER_MEMBERSHIP_ID,
                "owner_id": OWNER_ID,
                "manager_membership": MANAGER_MEMBERSHIP_ID,
                "manager_id": MANAGER_ID,
                "store_id": STORE_ID,
            },
        )
    # `list_members` 는 회원 조회 구현 소관이다(2026-08-04 포트 분리).
    repo = PostgresMemberQueries(sessionmaker(engine))
    query_count = 0

    def count_query(*_args):
        nonlocal query_count
        query_count += 1

    event.listen(engine, "before_cursor_execute", count_query)
    try:
        result = repo.list_members(limit=100)
    finally:
        event.remove(engine, "before_cursor_execute", count_query)

    assert result.total >= 4
    assert query_count == 3


def test_search_finds_a_member_by_the_phone_number_as_typed(db_client):
    """사용자가 치는 대로 찾는다 — 구분자를 넣든 안 넣든 같은 회원이 나온다.

    저장은 `Phone` 값객체 표기(숫자만)이고 화면도 그 표기를 보여준다. 그런데 사람은
    `010-5555-1996` 처럼 친다 — 검색어를 값객체로 접지 않으면 `LIKE` 가 안 맞아 0건이다.

    NOTE 정규화의 소유자는 값객체 하나여야 한다. 여기서 SQL 로 컬럼을 접으면 같은 규칙이
    두 벌이 되고, 그 둘이 갈리는 날 화면과 검색이 다시 어긋난다.

    **값객체 이전에 저장된 유물(`+82…`)은 이 테스트가 못 잡는다** — 그건 배포 시점에
    데이터를 고치는 마이그레이션(`20260804_0001`)의 몫이고, 마이그레이션이 끝난 뒤에
    어긋난 값을 집어넣는 테스트는 어떤 마이그레이션으로도 통과시킬 수 없다. 그쪽 검증은
    적용 전후 프로덕션 실측으로 한다.
    """
    client, engine = db_client
    with engine.begin() as conn:
        conn.execute(
            text("update members set phone = :p where id = :id"),
            {"p": "01055551996", "id": EXTRA_ID},
        )

    plain = _response_member_ids(client.get("/api/v1/dashboard/users?q=01055551996&limit=200"))
    assert str(EXTRA_ID) in plain, "저장 표기 그대로 쳐도 못 찾는다"

    typed = _response_member_ids(client.get("/api/v1/dashboard/users?q=010-5555-1996&limit=200"))
    assert str(EXTRA_ID) in typed, "구분자를 넣어 친 번호로 못 찾는다"


def test_get_unknown_member_returns_404_through_http(db_client):
    """없는 회원 단건 조회는 **HTTP 404** 다.

    NOTE 이 그물이 없던 시절엔 유스케이스의 404 승격을 지워도 단위 1건만 빨개졌다 — 형제
    라우트(`/users/{id}/memberships`)에는 HTTP 404 테스트가 있는데 이쪽만 없었다.
    승격이 사라지면 `None` 이 결과 조립으로 흘러 500 이 되고, 화면은 "서버 오류"를 본다.
    """
    client, _engine = db_client

    response = client.get("/api/v1/dashboard/users/10000000-0000-7000-8000-0000000000ff")

    assert response.status_code == 404, response.text
    assert response.json()["code"] == "MEMBER_NOT_FOUND"


def test_get_member_does_not_ask_twice_whether_the_member_exists(db_client):
    """GET 단건이 회원 존재를 **한 번만** 묻는다.

    NOTE 전에는 두 벌이었다 — 유스케이스가 정본 `find` 로 확인해 404 를 올리고, 조회 어댑터가
    `list_memberships` 안에서 `select 1 from members` 로 또 확인해 `None` 을 돌려줬다.
    그런데 그 두 번째 답은 호출부에서 `or []` 로 **버려진다**(이미 회원을 손에 들고 있으므로).
    답을 안 쓰는 질문이 매 요청 SQL 한 문장이었다.

    존재 판정의 소유자는 정본 포트 하나다.
    """
    client, engine = db_client
    statements: list[str] = []

    def record(_conn, _cursor, statement, *_rest):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    try:
        response = client.get(f"/api/v1/dashboard/users/{OWNER_ID}")
    finally:
        event.remove(engine, "before_cursor_execute", record)

    assert response.status_code == 200, response.text
    # 회원 표를 훑는 문장 중 컬럼을 하나도 안 가져오는 것 = 존재만 묻는 탐침.
    # (`select(literal(1))` 은 바인드 파라미터로 컴파일돼 `SELECT %(param_1)s ... FROM members` 가 된다.)
    # NOTE `FROM members` 로 찾으면 `FROM memberships` 가 부분문자열로 걸린다 — 뒤 공백까지 본다.
    normalized = [" ".join(st.split()) for st in statements]
    probes = [st for st in normalized if "FROM members " in st and "members.id," not in st]
    assert probes == [], f"존재를 또 묻는다({len(probes)}문장): {probes}"


def _response_member_ids(response) -> set[str]:
    assert response.status_code == 200, response.text
    return {item["id"] for item in response.json()["data"]["items"]}


# --- GET /users/{member_id}/memberships 정상 경로 (list_memberships + _member_exists + usecase return) ---


def test_list_memberships_returns_non_empty_result_for_member_with_memberships(db_client):
    # 실 SQL을 태워 회원의 소속 목록이 비어있지 않게 반환되는지 검증.
    # 저장소 list_memberships / _member_exists / _fetch_memberships 가 한 번에 켜진다.
    client, engine = db_client
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into memberships (id, member_id, store_id, store_role, status)
                values
                    (:active_membership, :owner_id, :store_id, 'owner', 'active'),
                    (:archived_membership, :owner_id, :store_2_id, 'staff', 'archived')
                """
            ),
            {
                "active_membership": uuid4(),
                "archived_membership": uuid4(),
                "owner_id": OWNER_ID,
                "store_id": STORE_ID,
                "store_2_id": STORE_2_ID,
            },
        )

    response = client.get(f"/api/v1/dashboard/users/{OWNER_ID}/memberships")

    assert response.status_code == 200, response.text
    memberships = response.json()["data"]
    assert len(memberships) == 2
    by_store = {m["store_id"]: m for m in memberships}
    assert set(by_store) == {str(STORE_ID), str(STORE_2_ID)}
    active = by_store[str(STORE_ID)]
    assert active["member_id"] == str(OWNER_ID)
    assert active["store_role"] == "owner"
    assert active["status"] == "active"
    assert active["store_name"] == "TG194 매장"
    archived = by_store[str(STORE_2_ID)]
    assert archived["store_role"] == "staff"
    assert archived["status"] == "archived"


def test_list_memberships_for_unknown_member_returns_404_not_empty_list(db_client):
    # None(회원 부재) vs [](소속 없음) 분기의 None 갈래.
    # 눈먼 구현이 200 []로 뒤집으면 이 테스트가 잡는다.
    client, _engine = db_client
    unknown_member_id = uuid4()

    response = client.get(f"/api/v1/dashboard/users/{unknown_member_id}/memberships")

    assert response.status_code == 404, response.text
    assert response.json()["code"] == "MEMBER_NOT_FOUND"


# --- GET /users 필터 (q · status · store_id) 가 실제로 행을 걸러내는지 ---


def test_list_users_query_filter_excludes_non_matching_rows(db_client):
    # q 필터를 무력화하면 ADMIN/MANAGER/EXTRA 가 다시 나타나 빨개진다.
    client, _engine = db_client

    unfiltered_ids = _response_member_ids(client.get("/api/v1/dashboard/users?limit=200"))
    assert {str(ADMIN_ID), str(OWNER_ID), str(MANAGER_ID), str(EXTRA_ID)} <= unfiltered_ids

    filtered_ids = _response_member_ids(client.get("/api/v1/dashboard/users?q=owner&limit=200"))
    assert str(OWNER_ID) in filtered_ids
    assert str(ADMIN_ID) not in filtered_ids
    assert str(MANAGER_ID) not in filtered_ids
    assert str(EXTRA_ID) not in filtered_ids


def test_list_users_status_filter_excludes_other_statuses(db_client):
    # status 필터를 무력화하면 active 회원 3명이 suspended 결과에 섞여 빨개진다.
    client, engine = db_client
    with engine.begin() as conn:
        conn.execute(
            text("update members set status = 'suspended', withdrawn_at = now() where id = :id"),
            {"id": EXTRA_ID},
        )

    unfiltered_ids = _response_member_ids(client.get("/api/v1/dashboard/users?limit=200"))
    assert {str(OWNER_ID), str(EXTRA_ID)} <= unfiltered_ids

    filtered_ids = _response_member_ids(client.get("/api/v1/dashboard/users?status=suspended&limit=200"))
    assert str(EXTRA_ID) in filtered_ids
    assert str(ADMIN_ID) not in filtered_ids
    assert str(OWNER_ID) not in filtered_ids
    assert str(MANAGER_ID) not in filtered_ids


def test_list_users_store_id_filter_excludes_members_not_in_store(db_client):
    # store_id 필터(EXISTS active 소속)를 무력화하면 다른 매장/무소속 회원이 나타나 빨개진다.
    client, engine = db_client
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into memberships (id, member_id, store_id, store_role, status)
                values
                    (:in_store, :owner_id, :store_id, 'staff', 'active'),
                    (:other_store, :manager_id, :store_2_id, 'staff', 'active')
                """
            ),
            {
                "in_store": uuid4(),
                "other_store": uuid4(),
                "owner_id": OWNER_ID,
                "manager_id": MANAGER_ID,
                "store_id": STORE_ID,
                "store_2_id": STORE_2_ID,
            },
        )

    filtered_ids = _response_member_ids(client.get(f"/api/v1/dashboard/users?store_id={STORE_ID}&limit=200"))
    assert str(OWNER_ID) in filtered_ids
    assert str(MANAGER_ID) not in filtered_ids
    assert str(ADMIN_ID) not in filtered_ids
    assert str(EXTRA_ID) not in filtered_ids


def test_list_users_store_id_filter_ignores_non_active_memberships(db_client):
    # EXISTS 절의 status='active' 조건 검증: archived 소속뿐이면 매장 필터에 걸리지 않는다.
    client, engine = db_client
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into memberships (id, member_id, store_id, store_role, status)
                values (:archived, :owner_id, :store_id, 'staff', 'archived')
                """
            ),
            {"archived": uuid4(), "owner_id": OWNER_ID, "store_id": STORE_ID},
        )

    filtered_ids = _response_member_ids(client.get(f"/api/v1/dashboard/users?store_id={STORE_ID}&limit=200"))
    assert str(OWNER_ID) not in filtered_ids


def test_patch_status_active_cannot_resurrect_a_withdrawn_member(db_client):
    """탈퇴한 회원을 `status="active"` 로 되살릴 수 없다.

    전에는 화이트리스트가 status 를 통과시키고 `withdrawn_at=None` 을 함께 써서, 편도라고
    정해둔 전이가 이 경로로 우회됐다. 이제 `reinstate()` 가 "탈퇴는 종착역"을 판정한다.
    """
    client, engine = db_client
    with engine.begin() as conn:
        conn.execute(
            text("update members set status = 'withdrawn', withdrawn_at = now() where id = :id"),
            {"id": EXTRA_ID},
        )

    response = client.patch(f"/api/v1/dashboard/users/{EXTRA_ID}", json={"status": "active"})

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "MEMBER_STATUS_TRANSITION_FORBIDDEN"
    with engine.connect() as conn:
        row = (
            conn.execute(text("select status from members where id = :id"), {"id": EXTRA_ID})
            .mappings()
            .first()
        )
    assert row["status"] == "withdrawn"


def test_patch_cannot_grant_platform_admin_twice(db_client):
    """이미 관리자인 회원을 또 승격할 수 없다 — 변경이 아닌 요청은 거부된다."""
    client, _engine = db_client

    first = client.patch(f"/api/v1/dashboard/users/{EXTRA_ID}", json={"is_platform_admin": True})
    assert first.status_code == 200, first.text

    second = client.patch(f"/api/v1/dashboard/users/{EXTRA_ID}", json={"is_platform_admin": True})
    assert second.status_code == 422, second.text
    assert second.json()["code"] == "INVALID_MEMBER_PAYLOAD"


def test_patch_phone_null_actually_clears_the_column(db_client):
    """`{"phone": null}` 은 전화번호를 **실제로 지운다** — 200 만 내고 마는 게 아니다.

    채널이 phone 만 비우기 금지 목록에서 뺐고(`UpdateDashboardMemberRequest.validate_partial`)
    `members.phone` 도 nullable 이다. 그런데 엔티티가 `None` 을 "이번에 안 바꿈"으로 읽으면,
    비우기가 거부도 반영도 아닌 **조용한 no-op** 이 된다 — 화면은 지운 줄 알고 DB 엔 남는다.
    응답만 보면 200 이라 안 잡히므로 컬럼을 직접 다시 읽는다.
    """
    client, engine = db_client
    with engine.begin() as conn:
        conn.execute(
            text("update members set phone = :p where id = :id"),
            {"p": "01012345678", "id": EXTRA_ID},
        )

    response = client.patch(f"/api/v1/dashboard/users/{EXTRA_ID}", json={"phone": None})

    assert response.status_code == 200, response.text
    assert response.json()["data"]["phone"] is None
    with engine.begin() as conn:
        stored = conn.execute(text("select phone from members where id = :id"), {"id": EXTRA_ID}).scalar_one()
    assert stored is None


def test_patch_phone_empty_string_clears_the_column_too(db_client):
    """빈 문자열도 비우기다 — FE 가 `trim() || null` 로 안 좁히고 그대로 보내는 경로."""
    client, engine = db_client
    with engine.begin() as conn:
        conn.execute(
            text("update members set phone = :p where id = :id"),
            {"p": "01012345678", "id": EXTRA_ID},
        )

    response = client.patch(f"/api/v1/dashboard/users/{EXTRA_ID}", json={"phone": ""})

    assert response.status_code == 200, response.text
    assert response.json()["data"]["phone"] is None


def test_patch_phone_value_still_updates(db_client):
    """비우기를 갈라 놓아도 값 세팅 경로는 그대로다(표기 정규화 포함)."""
    client, _engine = db_client

    response = client.patch(f"/api/v1/dashboard/users/{EXTRA_ID}", json={"phone": "010-9999-8888"})

    assert response.status_code == 200, response.text
    assert response.json()["data"]["phone"] == "01099998888"


def test_read_normalizes_legacy_contact_formatting(db_client):
    """읽기가 저장된 옛 표기를 한 벌로 모은다.

    쓰기 배선 이전에 저장된 값은 표기가 제각각이다(`010-1234-5678` · `+82 10-...` ·
    대문자 이메일). 읽는 길이 엔티티를 거치면 응답에서 같은 값으로 나온다 — 이게 읽기까지
    배선한 이유다. 전에는 행 값을 그대로 실어, 같은 번호가 화면마다 다르게 보이고
    목록의 전화번호 검색이 표기가 다르면 못 찾았다.
    """
    client, engine = db_client
    with engine.begin() as conn:
        conn.execute(
            text("update members set phone = :p, email = :e where id = :id"),
            {"p": "010-1234-5678", "e": "Extra.TG194@Example.COM", "id": EXTRA_ID},
        )

    response = client.get(f"/api/v1/dashboard/users/{EXTRA_ID}")

    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["phone"] == "01012345678"
    assert data["email"] == "extra.tg194@example.com"


def test_list_also_normalizes_contact_formatting(db_client):
    """목록도 같은 길을 탄다 — 건수가 많다고 도메인을 건너뛰지 않는다.

    한 페이지(50건) 엔티티를 세우는 값은 실측 0.469ms 로, 같은 쿼리의 계획 수립(0.782ms)보다
    싸다. "여러 건이라 비싸다"는 재보면 성립하지 않았다.
    """
    client, engine = db_client
    with engine.begin() as conn:
        conn.execute(
            text("update members set phone = :p where id = :id"),
            {"p": "+82 10-9999-8888", "id": EXTRA_ID},
        )

    response = client.get("/api/v1/dashboard/users")

    assert response.status_code == 200, response.text
    phones = {item["id"]: item["phone"] for item in response.json()["data"]["items"]}
    assert phones[str(EXTRA_ID)] == "01099998888"


def test_multi_store_member_gets_the_first_joined_store(db_client):
    """활성 멤버십이 여럿이면 **가장 먼저 소속된 매장**의 세션을 준다.

    래칫이다. 20260728_0001 로 "한 회원 = 활성 매장 1곳" 제약을 걷어내면서 활성 멤버십이 여럿일
    수 있게 됐는데, 그때까지 이 조회는 `order_by` 없는 `limit(1)` 이라 **로그인할 때마다 다른
    매장이 뽑힐 수 있었다.** 정렬을 지우거나 최근순으로 뒤집으면 이 테스트가 실패한다.

    최근순이 아니라 처음순인 이유(은수 결정): 처음 들어간 곳이 그 사람의 주 매장이고, 겸직으로
    매장이 하나 늘었다고 기존 사용자의 로그인 기본 화면이 옮겨가면 안 된다.
    """
    _, engine = db_client
    with engine.begin() as conn:
        # 두 번째 매장을 **먼저** 넣어 삽입 순서와 created_at 순서를 어긋나게 둔다 —
        # 정렬이 실제로 created_at 을 보는지 확인하기 위해서다.
        conn.execute(
            text(
                """
                insert into memberships (id, member_id, store_id, store_role, status, created_at)
                values (:id, :member_id, :store_id, 'staff', 'active', now() - interval '1 day')
                """
            ),
            {"id": uuid7(), "member_id": EXTRA_ID, "store_id": STORE_2_ID},
        )
        conn.execute(
            text(
                """
                insert into memberships (id, member_id, store_id, store_role, status, created_at)
                values (:id, :member_id, :store_id, 'owner', 'active', now() - interval '3 day')
                """
            ),
            {"id": uuid7(), "member_id": EXTRA_ID, "store_id": STORE_ID},
        )

    auth_engine = create_engine(DB_URL)
    try:
        repo = PostgresSessionQueries(sessionmaker(auth_engine))
        context = repo.find_first_store_session_context(EXTRA_ID)
    finally:
        auth_engine.dispose()

    assert context is not None
    # STORE_ID 가 3일 전, STORE_2_ID 가 1일 전 — 먼저 소속된 STORE_ID 가 나와야 한다.
    assert context.store.id == STORE_ID
    assert context.membership.store_role == "owner"


# ---------------------------------------------------------------------------
# 2026-08-02 — 선행 게이트가 "쓰는 갈래" 로 좁혀졌다 (구 동작과 갈리는 자리 둘)
# ---------------------------------------------------------------------------
#
# 구 원자 둘(`MembershipRepository.grant`·`transfer_owner`)은 **무조건 맨 앞에서**
# `ensure_member_and_store_connectable`(회원 active·미탈퇴, 매장 존재·운영 상태)을 걸었다.
# 조립이 `domain/services/membership/membership_grant_service.py` 로 올라가면서 그 게이트는 저장 시점
# 불변식으로 남았고(정본 C 와 U 의 재활성 갈래), **쓰지 않는 갈래에는 안 걸린다.**
#
# 아래 둘이 그 차이를 고정한다. 실패하면 "회귀" 가 아니라 "그 판단을 다시 하라" 는 뜻이다 —
# 게이트를 다시 무조건으로 되돌리려면 매장 상태를 조립 층에서 읽을 방법이 필요하고, 그
# 방향은 `StoreQueries.exists` docstring 이 이름으로 거절했다(엔티티 재구성이 새 실패 모드).


def test_granting_an_already_active_membership_is_idempotent_even_for_a_suspended_member(db_client):
    """멱등 반환은 **쓰기가 없어서** 회원 상태 게이트를 안 탄다 — 구 동작은 404 였다.

    같은 요청이 신규 삽입이었다면 정본 C 의 저장 시점 불변식이 그대로 404 를 낸다(아래
    `test_granting_a_new_membership_to_a_suspended_member_is_still_404` 가 그 짝이다).
    """
    client, engine = db_client
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into memberships (id, member_id, store_id, store_role, status)
                values (:id, :member_id, :store_id, 'staff', 'active')
                """
            ),
            {"id": MANAGER_MEMBERSHIP_ID, "member_id": MANAGER_ID, "store_id": STORE_ID},
        )
        conn.execute(
            text("update members set status = 'suspended' where id = :id"),
            {"id": MANAGER_ID},
        )

    res = client.post(
        f"/api/v1/dashboard/users/{MANAGER_ID}/memberships",
        json={"store_id": str(STORE_ID), "store_role": "staff"},
    )

    assert res.status_code == 200, res.text
    assert res.json()["data"]["id"] == str(MANAGER_MEMBERSHIP_ID)


def test_granting_a_new_membership_to_a_suspended_member_is_still_404(db_client):
    """신규 삽입 갈래는 게이트를 그대로 탄다 — 정본 C 의 저장 시점 불변식이다."""
    client, engine = db_client
    with engine.begin() as conn:
        conn.execute(
            text("update members set status = 'suspended' where id = :id"),
            {"id": MANAGER_ID},
        )

    res = client.post(
        f"/api/v1/dashboard/users/{MANAGER_ID}/memberships",
        json={"store_id": str(STORE_2_ID), "store_role": "staff"},
    )

    assert res.status_code == 404, res.text
    assert res.json()["code"] == "MEMBER_NOT_FOUND"
    with engine.connect() as conn:
        rows = conn.execute(
            text("select count(*) from memberships where member_id = :id and store_id = :store"),
            {"id": MANAGER_ID, "store": STORE_2_ID},
        ).scalar_one()
    assert rows == 0


def test_reactivating_a_membership_of_a_non_operating_store_is_still_409(db_client):
    """재활성 갈래도 게이트를 탄다 — U 의 저장 시점 불변식 ②다."""
    client, engine = db_client
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into memberships (id, member_id, store_id, store_role, status)
                values (:id, :member_id, :store_id, 'staff', 'archived')
                """
            ),
            {"id": MANAGER_MEMBERSHIP_ID, "member_id": MANAGER_ID, "store_id": STORE_ID},
        )
        conn.execute(text("update stores set status = 'ARCHIVED' where id = :id"), {"id": STORE_ID})

    res = client.post(
        f"/api/v1/dashboard/users/{MANAGER_ID}/memberships",
        json={"store_id": str(STORE_ID), "store_role": "staff"},
    )

    assert res.status_code == 409, res.text
    assert res.json()["code"] == "MEMBERSHIP_CONFLICT"
    with engine.connect() as conn:
        status = conn.execute(
            text("select status from memberships where id = :id"),
            {"id": MANAGER_MEMBERSHIP_ID},
        ).scalar_one()
    assert status == "archived"


# ---------------------------------------------------------------------------
# 2026-08-06 — 매장 게이트가 도메인 서비스에서 어댑터로 인라인됐다
# ---------------------------------------------------------------------------
#
# `MembershipRulesService.ensure_store_connectable` 이 걷혔다. 조건의 정본은
# `StoreStatus.is_connectable` 하나이고, 그것을 감싸 `STORE_NOT_FOUND`/`MEMBERSHIP_CONFLICT`
# 를 싣던 두 줄은 유일한 호출부(`membership_helpers.ensure_member_and_store_connectable`)로
# 들어갔다. 그 함수의 단위 테스트가 재던 4케이스가 **이 자리로 옮겨 온다** — 게이트가
# 저장 시점 불변식이라 실 DB·실 트랜잭션 위에서 재는 것이 원래 제 자리다.
#
# 비운영(ARCHIVED)→409 는 위 `test_reactivating_a_membership_of_a_non_operating_store_is_still_409`
# 가, 운영(ACTIVE)→통과는 파일 위쪽 성공 갈래들이 이미 잡고 있다. 아래 셋이 나머지다.


def test_granting_a_membership_for_an_unknown_store_is_404(db_client):
    """존재 판정이 상태 판정보다 **앞**이다 — 순서가 곧 404/409 계약이다.

    FK 가 있어 INSERT 자체도 실패하겠지만, 그건 500(IntegrityError)이지 404 가 아니다.
    이 어서션이 재는 것은 **게이트가 INSERT 앞에 선다**는 것이다.
    """
    client, engine = db_client
    unknown_store_id = UUID("20000000-0000-7000-8000-0000000000ff")

    res = client.post(
        f"/api/v1/dashboard/users/{MANAGER_ID}/memberships",
        json={"store_id": str(unknown_store_id), "store_role": "staff"},
    )

    assert res.status_code == 404, res.text
    assert res.json()["code"] == "STORE_NOT_FOUND"
    with engine.connect() as conn:
        rows = conn.execute(
            text("select count(*) from memberships where member_id = :id"),
            {"id": MANAGER_ID},
        ).scalar_one()
    assert rows == 0


def test_granting_a_new_membership_for_a_suspended_store_is_409(db_client):
    """일시 중지(INACTIVE)도 비운영이다 — 보관 종료(ARCHIVED)만 막는 게 아니다."""
    client, engine = db_client
    with engine.begin() as conn:
        conn.execute(text("update stores set status = 'INACTIVE' where id = :id"), {"id": STORE_2_ID})

    res = client.post(
        f"/api/v1/dashboard/users/{MANAGER_ID}/memberships",
        json={"store_id": str(STORE_2_ID), "store_role": "staff"},
    )

    assert res.status_code == 409, res.text
    assert res.json()["code"] == "MEMBERSHIP_CONFLICT"
    with engine.connect() as conn:
        rows = conn.execute(
            text("select count(*) from memberships where member_id = :id and store_id = :store"),
            {"id": MANAGER_ID, "store": STORE_2_ID},
        ).scalar_one()
    assert rows == 0


def test_granting_a_membership_for_an_onboarding_store_is_allowed(db_client):
    """게이트의 **통과 쪽** — 준비 중(ONBOARDING) 매장에도 사람을 붙일 수 있다.

    이 값이 없으면 조건을 뒤집거나 `False` 로 못 박아도 위 거부 갈래들은 그대로 초록이다.
    준비 중 매장에 사람을 못 붙이면 매장 설치 자체가 막힌다
    (`StoreStatus.is_connectable` 이 ONBOARDING 을 허용하는 이유).
    """
    client, engine = db_client
    with engine.begin() as conn:
        conn.execute(text("update stores set status = 'ONBOARDING' where id = :id"), {"id": STORE_2_ID})

    res = client.post(
        f"/api/v1/dashboard/users/{MANAGER_ID}/memberships",
        json={"store_id": str(STORE_2_ID), "store_role": "staff"},
    )

    assert res.status_code == 200, res.text
    with engine.connect() as conn:
        row = (
            conn.execute(
                text(
                    "select store_role, status from memberships where member_id = :id and store_id = :store"
                ),
                {"id": MANAGER_ID, "store": STORE_2_ID},
            )
            .mappings()
            .one()
        )
    assert (row["store_role"], row["status"]) == ("staff", "active")


def test_owner_put_on_an_existing_owner_of_a_non_operating_store_still_writes(db_client):
    """전이가 하나도 없는 승격은 U 를 타지만 게이트는 안 탄다 — 구 동작은 409 였다.

    U 의 저장 시점 불변식 ②는 "비활성 → 활성" 에만 걸린다. 그래서 이미 owner·active 면
    `updated_at` 만 오르고 200 이다. 그 무조건 UPDATE 자체가 구 `transfer_store_owner` 의
    계약이라(포트 docstring), 여기서 재는 것은 **행이 실제로 다시 쓰였는가**다.
    """
    client, engine = db_client
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into memberships (id, member_id, store_id, store_role, status)
                values (:id, :member_id, :store_id, 'owner', 'active')
                """
            ),
            {"id": OWNER_MEMBERSHIP_ID, "member_id": OWNER_ID, "store_id": STORE_ID},
        )
        conn.execute(text("update stores set status = 'ARCHIVED' where id = :id"), {"id": STORE_ID})
        before = conn.execute(
            text("select updated_at from memberships where id = :id"),
            {"id": OWNER_MEMBERSHIP_ID},
        ).scalar_one()

    res = client.put(
        f"/api/v1/dashboard/stores/{STORE_ID}/owner",
        json={"member_id": str(OWNER_ID)},
    )

    assert res.status_code == 200, res.text
    with engine.connect() as conn:
        after = conn.execute(
            text("select updated_at from memberships where id = :id"),
            {"id": OWNER_MEMBERSHIP_ID},
        ).scalar_one()
    assert after > before


class _Boom(RuntimeError):
    """부여 조립 뒤에서 터지는 남의 실패 — 실 DB 트랜잭션을 오염시키지 않는 파이썬 예외."""


def test_grant_assembly_is_one_lump_r_sees_it_and_a_failure_leaves_nothing(db_client):
    """**세 슬롯이 한 덩어리**인지 잰다(`MembershipGrantService` 모듈 docstring).

    NOTE **위의 HTTP 갈래들은 이걸 못 잰다.** 전부 성공 경로인데다, `grant`
    도 `promote_to_owner` 도 한 번 불릴 때 쓰기 슬롯을 **최대 하나만** 태운다(`create`
    아니면 `update`, 멱등이면 아무것도) — 쓰기가 하나면 그것이 자기 트랜잭션에서 커밋되든
    남의 것에 합류하든 밖에서 본 결과가 같다. 경계가 드러나는 자리는 둘뿐이고,
    ① 같은 블록에서 R 이 방금 쓴 것을 보는가 ② 블록이 터지면 C 가 안 남는가 —
    둘 다 조립을 직접 태워야 관측된다.

    (1) `MembershipGrantService.grant` 를 한 블록에서 두 번 부른다. 두 번째의 `find_by` 가
        첫 번째의 **미커밋 INSERT** 를 봐야 멱등이 된다. `find_by` 가 자기 세션을 열면
        (지금 코드의 `current_session()` 분기를 지우면) 못 보고 `create` 를 또 불러
        `uq_memberships_member_id_store_id` 에 걸린다. 그 분기를 지워도 2026-08-02 시점의
        전건이 초록이었다 — 즉 이 어서션이 생기기 전까지 그 분기는 **점유자가 없었다.**
    (2) 블록 안에서 남이 터지면 방금 만든 소속이 안 남는다. 초대 소비가 자기
        `with unit_of_work:` 안에서 이 서비스를 부르는 이유가 그것이다 — 그쪽 실 경로는
        `tests/integration/test_dashboard_invitation_api_db.py::test_i15_…` 가 잰다.

    **뮤테이션 실측(2026-08-02):** (1)은 `find_by` 의 합류 분기 제거에서, (2)는
    `write_tx` 의 합류 분기 제거와 `SqlAlchemyUnitOfWork.__exit__` 의 롤백→커밋에서
    빨개진다.
    """
    _client, engine = db_client
    session_factory = sessionmaker(engine)
    repo = PostgresMembershipRepository(session_factory, MembershipRulesService())
    grant_service = MembershipGrantService(repo)
    uow = SqlAlchemyUnitOfWork(session_factory)
    now = datetime.now(timezone.utc)

    # (1) R 이 덩어리 안을 본다.
    with uow:
        first = grant_service.grant(member_id=EXTRA_ID, store_id=STORE_2_ID, role=StoreRole.STAFF, now=now)
        second = grant_service.grant(member_id=EXTRA_ID, store_id=STORE_2_ID, role=StoreRole.STAFF, now=now)
    assert second.id == first.id, "같은 블록의 두 번째 부여가 첫 번째를 못 봤다"

    # (2) 블록이 터지면 아무것도 안 남는다.
    with pytest.raises(_Boom):
        with uow:
            grant_service.grant(member_id=MANAGER_ID, store_id=STORE_2_ID, role=StoreRole.STAFF, now=now)
            raise _Boom

    with engine.connect() as conn:
        rows = (
            conn.execute(
                text("select member_id from memberships where store_id = :s"),
                {"s": STORE_2_ID},
            )
            .scalars()
            .all()
        )
    assert rows == [EXTRA_ID], "블록이 터졌는데 부여가 커밋됐다"
