from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker

from app.common.dependencies import (
    get_archive_dashboard_membership_usecase,
    get_create_dashboard_membership_usecase,
    get_create_dashboard_member_usecase,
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
from app.core.adapters.outbound.persistence.postgres_admin_membership_repository import (
    PostgresAdminMembershipRepository,
)
from app.core.adapters.outbound.persistence.postgres_admin_member_repository import (
    PostgresAdminMemberRepository,
)
from app.core.adapters.outbound.persistence.postgres_auth_repository import PostgresAuthRepository
from app.core.adapters.outbound.persistence.postgres_member_repository import PostgresMemberRepository
from app.core.domain.services.auth_service import (
    can_claim_pending,
    normalize_email,
    resolve_member_name,
)
from app.core.application.member import (
    CreateMemberUsecase,
    GetMemberUsecase,
    ListMembersUsecase,
    SuspendMemberUsecase,
    UpdateMemberUsecase,
)
from app.core.application.membership.admin_membership_usecases import (
    ArchiveMembershipUsecase,
    CreateMembershipUsecase,
    ListMembershipsUsecase,
    TransferStoreOwnerUsecase,
    UpdateMembershipUsecase,
)
from app.core.ports.external.dashboard_auth import DashboardSession

from tests.integration.conftest import make_integration_engine


DB_URL = "postgresql+psycopg://tempio:tempio@localhost:5432/tempio"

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
    membership_repo = PostgresAdminMembershipRepository(session_factory)
    user_repo = PostgresAdminMemberRepository(session_factory)
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(dashboard_router, prefix="/api/v1")
    app.dependency_overrides[get_dashboard_admin_session] = lambda: DashboardSession(
        member_id=str(ADMIN_ID),
        email="admin.tg194@example.com",
        is_platform_admin=True,
    )
    app.dependency_overrides[get_list_dashboard_members_usecase] = lambda: ListMembersUsecase(user_repo)
    app.dependency_overrides[get_dashboard_user_usecase] = lambda: GetMemberUsecase(user_repo)
    app.dependency_overrides[get_create_dashboard_member_usecase] = lambda: CreateMemberUsecase(user_repo)
    app.dependency_overrides[get_update_dashboard_member_usecase] = lambda: UpdateMemberUsecase(user_repo)
    app.dependency_overrides[get_suspend_dashboard_member_usecase] = lambda: SuspendMemberUsecase(user_repo)
    app.dependency_overrides[get_list_dashboard_memberships_usecase] = lambda: ListMembershipsUsecase(
        membership_repo
    )
    app.dependency_overrides[get_create_dashboard_membership_usecase] = lambda: CreateMembershipUsecase(
        membership_repo
    )
    app.dependency_overrides[get_update_dashboard_membership_usecase] = lambda: UpdateMembershipUsecase(
        membership_repo
    )
    app.dependency_overrides[get_archive_dashboard_membership_usecase] = lambda: ArchiveMembershipUsecase(
        membership_repo
    )
    app.dependency_overrides[get_transfer_store_owner_usecase] = lambda: TransferStoreOwnerUsecase(
        membership_repo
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
    assert response.json()["code"] == "DASHBOARD_LAST_OWNER_FORBIDDEN"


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
    auth_repo = PostgresAuthRepository(sessionmaker(_auth_engine))
    try:
        assert auth_repo.find_active_membership_context_by_member_id(MANAGER_ID) is None

        reactivate_res = client.patch(
            f"/api/v1/dashboard/users/{MANAGER_ID}",
            json={"status": "active"},
        )
        assert reactivate_res.status_code == 200, reactivate_res.text
        assert reactivate_res.json()["data"]["status"] == "active"
        assert reactivate_res.json()["data"]["withdrawn_at"] is None
        context = auth_repo.find_active_membership_context_by_member_id(MANAGER_ID)
    finally:
        _auth_engine.dispose()
    assert context is not None
    assert context.member.id == MANAGER_ID


def test_self_suspend_is_blocked(db_client):
    client, _engine = db_client

    response = client.delete(f"/api/v1/dashboard/users/{ADMIN_ID}")

    assert response.status_code == 403
    assert response.json()["code"] == "DASHBOARD_SELF_LOCKOUT_FORBIDDEN"


def test_patch_self_platform_admin_demotion_is_blocked_through_dto(db_client):
    # 라우터의 req.model_dump(exclude_unset=True) → _would_self_lockout("is_platform_admin") 계약을
    # DTO 필드명째로 건너는 유일한 커버. 필드명이나 model_dump 인자가 바뀌면 가드가 조용히 꺼진다.
    client, engine = db_client

    response = client.patch(
        f"/api/v1/dashboard/users/{ADMIN_ID}",
        json={"is_platform_admin": False},
    )

    assert response.status_code == 403
    assert response.json()["code"] == "DASHBOARD_SELF_LOCKOUT_FORBIDDEN"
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
    assert response.json()["code"] == "DASHBOARD_SELF_LOCKOUT_FORBIDDEN"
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
    assert response.json()["code"] == "DASHBOARD_LAST_OWNER_FORBIDDEN"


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
                text(
                    "select store_id from memberships "
                    "where member_id = :member_id and status = 'active'"
                ),
                {"member_id": MANAGER_ID},
            )
        }
    assert active_store_ids == {str(STORE_ID), str(STORE_2_ID)}


def test_dashboard_created_pending_member_is_claimed_by_verified_mobile_oauth(db_client):
    client, engine = db_client
    email = "pending.claim.tg194@example.com"

    create_res = client.post(
        "/api/v1/dashboard/users",
        json={
            "email": email,
            "name": "Pending Claim",
            "membership": {"store_id": str(STORE_ID), "store_role": "staff"},
        },
    )
    assert create_res.status_code == 201, create_res.text
    assert create_res.json()["data"]["oauth_provider"] is None
    member_id = UUID(create_res.json()["data"]["id"])

    _auth_engine = create_engine(DB_URL)
    auth_repo = PostgresMemberRepository(sessionmaker(_auth_engine), invite_code_hash_secret="secret")
    try:
        email_normalized = normalize_email(email)
        claimed = auth_repo.find_or_create_member_by_oauth(
            "kakao",
            "kakao-real-subject-tg194",
            email_normalized,
            "Kakao Name",
            resolve_member_name("Kakao Name"),
            can_claim_pending(email_verified=True, email_normalized=email_normalized),
        )
        context = PostgresAuthRepository(
            sessionmaker(_auth_engine)
        ).find_active_membership_context_by_member_id(claimed.id)
    finally:
        _auth_engine.dispose()

    assert claimed.id == member_id
    assert context is not None
    assert context.member.id == member_id
    assert context.member.oauth_provider == "kakao"
    assert context.membership.store_id == STORE_ID
    detail_res = client.get(f"/api/v1/dashboard/users/{member_id}")
    assert detail_res.status_code == 200, detail_res.text
    assert detail_res.json()["data"]["oauth_provider"] == "kakao"
    with engine.connect() as conn:
        count = conn.execute(
            text("select count(*) from members where lower(email) = :email"),
            {"email": email},
        ).scalar_one()
    assert count == 1


def test_pending_member_email_edit_rewrites_pending_subject_for_mobile_claim(db_client):
    client, engine = db_client
    old_email = "pending.old.tg194@example.com"
    new_email = "pending.new.tg194@example.com"

    create_res = client.post(
        "/api/v1/dashboard/users",
        json={
            "email": old_email,
            "name": "Pending Rename",
            "membership": {"store_id": str(STORE_ID), "store_role": "staff"},
        },
    )
    assert create_res.status_code == 201, create_res.text
    member_id = UUID(create_res.json()["data"]["id"])

    patch_res = client.patch(
        f"/api/v1/dashboard/users/{member_id}",
        json={"email": new_email},
    )
    assert patch_res.status_code == 200, patch_res.text

    _auth_engine = create_engine(DB_URL)
    auth_repo = PostgresMemberRepository(sessionmaker(_auth_engine), invite_code_hash_secret="secret")
    try:
        email_normalized = normalize_email(new_email)
        claimed = auth_repo.find_or_create_member_by_oauth(
            "kakao",
            "kakao-renamed-pending-subject-tg194",
            email_normalized,
            "Renamed Kakao",
            resolve_member_name("Renamed Kakao"),
            can_claim_pending(email_verified=True, email_normalized=email_normalized),
        )
        context = PostgresAuthRepository(
            sessionmaker(_auth_engine)
        ).find_active_membership_context_by_member_id(claimed.id)
    finally:
        _auth_engine.dispose()

    assert claimed.id == member_id
    assert context is not None
    assert context.membership.store_id == STORE_ID
    with engine.connect() as conn:
        row = (
            conn.execute(
                text("select oauth_provider, oauth_subject from members where id = :id"),
                {"id": member_id},
            )
            .mappings()
            .first()
        )
        count = conn.execute(
            text("select count(*) from members where lower(email) = :email"),
            {"email": new_email},
        ).scalar_one()
    assert row["oauth_provider"] == "kakao"
    assert row["oauth_subject"] == "kakao-renamed-pending-subject-tg194"
    assert count == 1


def test_unverified_oauth_does_not_claim_pending_member(db_client):
    client, engine = db_client
    email = "pending.unverified.tg194@example.com"
    create_res = client.post(
        "/api/v1/dashboard/users",
        json={"email": email, "name": "Pending Unverified"},
    )
    assert create_res.status_code == 201, create_res.text
    pending_id = UUID(create_res.json()["data"]["id"])

    _auth_engine = create_engine(DB_URL)
    auth_repo = PostgresMemberRepository(sessionmaker(_auth_engine), invite_code_hash_secret="secret")
    try:
        email_normalized = normalize_email(email)
        member = auth_repo.find_or_create_member_by_oauth(
            "google",
            "google-unverified-subject-tg194",
            email_normalized,
            "Unverified Google",
            resolve_member_name("Unverified Google"),
            can_claim_pending(email_verified=False, email_normalized=email_normalized),
        )
    finally:
        _auth_engine.dispose()

    assert member.id != pending_id
    with engine.connect() as conn:
        count = conn.execute(
            text("select count(*) from members where lower(email) = :email"),
            {"email": email},
        ).scalar_one()
    assert count == 2


def test_mobile_oauth_does_not_claim_platform_admin_pending_member(db_client):
    client, engine = db_client
    email = "pending.admin.tg194@example.com"

    create_res = client.post(
        "/api/v1/dashboard/users",
        json={
            "email": email,
            "name": "Pending Admin",
            "is_platform_admin": True,
        },
    )
    assert create_res.status_code == 201, create_res.text
    pending_id = UUID(create_res.json()["data"]["id"])

    _auth_engine = create_engine(DB_URL)
    auth_repo = PostgresMemberRepository(sessionmaker(_auth_engine), invite_code_hash_secret="secret")
    try:
        email_normalized = normalize_email(email)
        member = auth_repo.find_or_create_member_by_oauth(
            "kakao",
            "kakao-platform-admin-should-not-claim-tg194",
            email_normalized,
            "Mobile Kakao",
            resolve_member_name("Mobile Kakao"),
            can_claim_pending(email_verified=True, email_normalized=email_normalized),
        )
    finally:
        _auth_engine.dispose()

    assert member.id != pending_id
    with engine.connect() as conn:
        pending = (
            conn.execute(
                text("select oauth_subject, is_platform_admin from members where id = :id"),
                {"id": pending_id},
            )
            .mappings()
            .first()
        )
        count = conn.execute(
            text("select count(*) from members where lower(email) = :email"),
            {"email": email},
        ).scalar_one()
    assert pending["oauth_subject"] == f"pending:{email}"
    assert pending["is_platform_admin"] is True
    assert count == 2


def test_active_membership_post_conflicting_role_returns_409(db_client):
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
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "DASHBOARD_ACTIVE_MEMBERSHIP_ROLE_CONFLICT"
    with engine.connect() as conn:
        role = conn.execute(
            text("select store_role from memberships where id = :id"),
            {"id": MANAGER_MEMBERSHIP_ID},
        ).scalar_one()
    assert role == "staff"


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
    repo = PostgresAdminMemberRepository(sessionmaker(engine))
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
    assert response.json()["code"] == "DASHBOARD_USER_NOT_FOUND"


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
    assert second.json()["code"] == "DASHBOARD_INVALID_USER_PAYLOAD"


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
