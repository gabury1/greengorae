from datetime import datetime, timezone
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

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
from app.common.error import AppException, MemberErrorCode, MembershipErrorCode
from app.common.error.error_handler import register_error_handlers
from app.core.adapters.inbound.api_v1_router import api_v1_router
from app.core.ports.external.dashboard_auth import DashboardSession
from app.core.application.membership.transfer_store_owner_usecase import OwnerTransferResult
from app.core.application.member.result.member_detail_result import MemberDetailResult
from app.core.application.member.list_members_usecase import MemberListResult
from app.core.application.membership.result.membership_result import MembershipResult

MEMBER_ID = UUID("11111111-1111-7111-8111-111111111111")
OTHER_MEMBER_ID = UUID("22222222-2222-7222-8222-222222222222")
STORE_ID = UUID("33333333-3333-7333-8333-333333333333")
MEMBERSHIP_ID = UUID("44444444-4444-7444-8444-444444444444")
NOW = datetime(2026, 7, 9, tzinfo=timezone.utc)


def _membership(*, member_id=MEMBER_ID, role="manager", status="active"):
    return MembershipResult(
        id=MEMBERSHIP_ID,
        member_id=member_id,
        store_id=STORE_ID,
        store_name="테스트 매장",
        store_status="ACTIVE",
        store_role=role,
        status=status,
        created_at=NOW,
        updated_at=NOW,
    )


def _user(*, member_id=MEMBER_ID, status="active"):
    return MemberDetailResult(
        id=member_id,
        email="owner@example.com",
        name="Owner",
        phone="010-0000-0000",
        oauth_provider="kakao",
        is_platform_admin=True,
        status=status,
        withdrawn_at=None,
        created_at=NOW,
        updated_at=NOW,
        memberships=[_membership(member_id=member_id)],
    )


class FakeListUsers:
    def __init__(self):
        self.calls = []

    def execute(self, **kwargs):
        self.calls.append(kwargs)
        return MemberListResult(items=[_user()], total=1)


class FakeGetUser:
    def execute(self, *, member_id):
        return _user(member_id=member_id)


class FakeCreateUser:
    def __init__(self):
        self.calls = []

    def execute(self, **kwargs):
        self.calls.append(kwargs)
        return _user(member_id=OTHER_MEMBER_ID)


class FakeUpdateUser:
    def __init__(self, error=None):
        self.error = error
        self.calls = []

    def execute(self, *, member_id, admin, **fields):
        # 더블 시그니처를 유스케이스와 1:1 로 맞춘다 — 인자 이름이 갈리면 여기가 TypeError 로
        # 빨개져, 라우터가 옛 계약으로 부르는 것을 단위에서 잡는다.
        self.calls.append((member_id, fields, admin))
        if self.error is not None:
            raise AppException(self.error)
        return _user(member_id=member_id, status=fields.get("status", "active"))


class FakeSuspendUser:
    # 더블 시그니처를 유스케이스와 1:1 로 맞춘다 — `admin` 을 걷은 것이 여기서도 보여야 한다.
    def execute(self, *, member_id):
        return _user(member_id=member_id, status="suspended")


class FakeListMemberships:
    def execute(self, *, member_id):
        return [_membership(member_id=member_id)]


class FakeCreateMembership:
    def __init__(self):
        self.calls = []

    def execute(self, **kwargs):
        self.calls.append(kwargs)
        return _membership(member_id=kwargs["member_id"], role=kwargs["store_role"])


class FakeUpdateMembership:
    def __init__(self, error=None):
        self.error = error

    def execute(self, **kwargs):
        if self.error is not None:
            raise AppException(self.error)
        return _membership(member_id=kwargs["member_id"], role=kwargs["fields"].get("store_role", "manager"))


class FakeArchiveMembership:
    def execute(self, **kwargs):
        return _membership(member_id=kwargs["member_id"], status="archived")


class FakeTransferOwner:
    def execute(self, **kwargs):
        return OwnerTransferResult(
            store_id=kwargs["store_id"],
            owner=_membership(member_id=kwargs["member_id"], role="owner"),
            previous_owner=None,
        )


def build_client(**overrides):
    app = FastAPI()
    app.include_router(api_v1_router)
    register_error_handlers(app)
    app.dependency_overrides[get_dashboard_admin_session] = lambda: DashboardSession(
        member_id=str(MEMBER_ID),
        email="admin@example.com",
        is_platform_admin=True,
    )
    app.dependency_overrides[get_list_dashboard_members_usecase] = lambda: overrides.get(
        "list_members", FakeListUsers()
    )
    app.dependency_overrides[get_dashboard_user_usecase] = lambda: overrides.get("get_member", FakeGetUser())
    app.dependency_overrides[get_update_dashboard_member_usecase] = lambda: overrides.get(
        "update_member", FakeUpdateUser()
    )
    app.dependency_overrides[get_suspend_dashboard_member_usecase] = lambda: overrides.get(
        "suspend_member", FakeSuspendUser()
    )
    app.dependency_overrides[get_list_dashboard_memberships_usecase] = lambda: overrides.get(
        "list_memberships", FakeListMemberships()
    )
    app.dependency_overrides[get_create_dashboard_membership_usecase] = lambda: overrides.get(
        "create_membership", FakeCreateMembership()
    )
    app.dependency_overrides[get_update_dashboard_membership_usecase] = lambda: overrides.get(
        "update_membership", FakeUpdateMembership()
    )
    app.dependency_overrides[get_archive_dashboard_membership_usecase] = lambda: overrides.get(
        "archive_membership", FakeArchiveMembership()
    )
    app.dependency_overrides[get_transfer_store_owner_usecase] = lambda: overrides.get(
        "transfer_owner", FakeTransferOwner()
    )
    return TestClient(app)


def test_list_users_returns_success_envelope_and_passes_filters():
    lister = FakeListUsers()
    client = build_client(list_members=lister)

    response = client.get(f"/api/v1/dashboard/users?q=owner&status=active&store_id={STORE_ID}&limit=25")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == 200
    assert body["data"]["total"] == 1
    assert body["data"]["items"][0]["oauth_provider"] == "kakao"
    assert body["data"]["items"][0]["memberships"][0]["store_id"] == str(STORE_ID)
    assert lister.calls == [{"query": "owner", "status": "active", "store_id": STORE_ID, "limit": 25}]


def test_create_user_endpoint_is_closed_and_rejects_every_request():
    """회원 생성 창구는 닫혀 있다 — 본문이 무엇이든 501 로 거절한다.

    404 가 아니라 501 인 것이 요점이다. 404 는 "경로가 틀렸나"를 의심하게 하지만 501 은
    "서버가 아직 이 기능을 안 만들었다"를 분명히 말한다. 본문을 받지 않으므로 잘못된
    페이로드가 422 로 먼저 떨어져 닫힌 사실을 가리는 일도 없다.
    """
    client = build_client()

    for payload in ({}, {"email": "a@b.com", "name": "신규"}, {"아무": "값"}):
        response = client.post("/api/v1/dashboard/users", json=payload)

        assert response.status_code == 501
        assert response.json()["code"] == "MEMBER_CREATE_NOT_IMPLEMENTED"


def test_user_detail_patch_and_delete_routes():
    update = FakeUpdateUser()
    client = build_client(update_member=update)

    detail = client.get(f"/api/v1/dashboard/users/{MEMBER_ID}")
    patch = client.patch(f"/api/v1/dashboard/users/{MEMBER_ID}", json={"name": "새 이름"})
    # 자기 자신 삭제는 forbid_self_target 이 403 으로 막는다 — 여기선 남을 지우는 경로를 본다.
    delete = client.delete(f"/api/v1/dashboard/users/{OTHER_MEMBER_ID}")

    assert detail.status_code == 200
    assert patch.status_code == 200
    assert delete.status_code == 200
    assert update.calls[0][1] == {"name": "새 이름"}
    assert delete.json()["data"]["status"] == "suspended"


def test_self_lockout_error_returns_403_envelope():
    client = build_client(update_member=FakeUpdateUser(error=MemberErrorCode.SELF_LOCKOUT_FORBIDDEN))

    response = client.patch(f"/api/v1/dashboard/users/{MEMBER_ID}", json={"is_platform_admin": False})

    assert response.status_code == 403
    assert response.json()["code"] == "SELF_LOCKOUT_FORBIDDEN"


def test_membership_routes_and_owner_transfer():
    creator = FakeCreateMembership()
    client = build_client(create_membership=creator)

    list_res = client.get(f"/api/v1/dashboard/users/{MEMBER_ID}/memberships")
    create_res = client.post(
        f"/api/v1/dashboard/users/{MEMBER_ID}/memberships",
        json={"store_id": str(STORE_ID), "store_role": "manager"},
    )
    patch_res = client.patch(
        f"/api/v1/dashboard/users/{MEMBER_ID}/memberships/{MEMBERSHIP_ID}",
        json={"store_role": "viewer"},
    )
    delete_res = client.delete(f"/api/v1/dashboard/users/{MEMBER_ID}/memberships/{MEMBERSHIP_ID}")
    transfer_res = client.put(
        f"/api/v1/dashboard/stores/{STORE_ID}/owner",
        json={"member_id": str(OTHER_MEMBER_ID)},
    )

    assert list_res.status_code == 200
    assert create_res.status_code == 200
    assert patch_res.json()["data"]["store_role"] == "viewer"
    assert delete_res.json()["data"]["status"] == "archived"
    assert transfer_res.json()["data"]["owner"]["member_id"] == str(OTHER_MEMBER_ID)
    assert creator.calls[0] == {
        "member_id": MEMBER_ID,
        "store_id": STORE_ID,
        "store_role": "manager",
    }


def test_last_owner_archive_error_returns_409_envelope():
    client = build_client(
        update_membership=FakeUpdateMembership(error=MembershipErrorCode.LAST_OWNER_FORBIDDEN)
    )

    response = client.patch(
        f"/api/v1/dashboard/users/{MEMBER_ID}/memberships/{MEMBERSHIP_ID}",
        json={"status": "archived"},
    )

    assert response.status_code == 409
    assert response.json()["code"] == "LAST_OWNER_FORBIDDEN"


def test_dashboard_member_dto_rejects_trailing_control_chars_in_email():
    """B-2 회귀 방어: 양끝 제어문자(CRLF 등)를 단 email을 DTO가 422로 거부한다.

    제어문자 검사는 `strip()` 한 probe 가 아니라 **원문**을 봐야 한다 — 양끝 CRLF 는 strip 이
    먼저 떼어내 검사를 통과시키고, 그 값이 에러 detail·로그로 echo 될 때 로그 인젝션 방벽이
    뚫린다. 판정은 `Email` 값객체가 지고 DTO 는 그 거절을 422 로 번역할 뿐이다(2026-08-04).
    """
    from pydantic import ValidationError

    from app.core.adapters.inbound.dto.dashboard_request import UpdateDashboardMemberRequest

    for bad in ("user@example.com\r\n", "user@example.com\x1f", "\tuser@example.com"):
        with pytest.raises(ValidationError):
            UpdateDashboardMemberRequest(email=bad, name="x")

    # DTO 를 통과한 값은 이미 정규화돼 있다 — 유스케이스가 다시 손대지 않는다.
    ok = UpdateDashboardMemberRequest(email="  User@Example.com  ", name="x")
    assert ok.email == "user@example.com"


@pytest.mark.parametrize(
    ("addr", "왜"),
    [
        ("a" * 250 + "@x.com", "256자 — DTO 상한(320)과 Email 상한(254) 사이"),
        ("a" * 314 + "@x.com", "320자 정각 — DTO 가 딱 통과시키는 최대"),
        ("user@example.com", "평범한 값 — 대조군"),
        ("  User@Example.com  ", "양끝 공백·대문자"),
    ],
)
def test_every_email_the_dto_accepts_the_entity_can_hold(addr, 왜):
    """DTO 가 통과시킨 이메일은 엔티티가 반드시 받을 수 있어야 한다. {왜}

    NOTE 두 상한이 갈리면 그 사이 값은 422 가 아니라 **500** 이 된다. 엔티티가 던지는 것은
    `AppException` 이 아니라 raw pydantic `ValidationError` 이고, 그건 핸들러 셋
    (`AppException`·`HTTPException`·`RequestValidationError`) 어디에도 안 걸려
    `Exception` 핸들러로 떨어진다 — 사용자 입력 오류가 서버 오류로 보고된다.

    DTO 가 막았으면(422) 정상이다. 여기서 재는 것은 **DTO 를 통과한 값**뿐이다.
    """
    from pydantic import ValidationError

    from app.core.adapters.inbound.dto.dashboard_request import UpdateDashboardMemberRequest
    from app.core.domain.models.member.member import Member

    try:
        accepted = UpdateDashboardMemberRequest(email=addr, name="x").email
    except ValidationError:
        return  # DTO 가 거절했다 — 422 로 나간다. 갈라진 자리가 아니다.

    member = Member(
        id=MEMBER_ID,
        name="홍길동",
        oauth_provider="kakao",
        oauth_subject="s1",
        created_at=NOW,
        updated_at=NOW,
    )
    member.change(now=NOW, email=accepted)


def test_self_suspend_is_blocked_by_authorization_layer():
    """자기 자신 정지는 라우트의 인가 의존성이 막는다 — 유스케이스까지 가지 않는다.

    이건 도메인 규칙이 아니다. 어겨도 데이터가 모순되지 않고, 관리자가 자기 접근을 잃어
    아무도 풀어줄 수 없게 될 뿐이다. 그래서 엔티티가 아니라 인가 층이 진다
    (엔티티는 "이 상태가 유효한가"만, 인가 층은 "누가 해도 되나"를 진다).

    라우트 선언에 `dependencies=[Depends(forbid_self_target)]` 한 줄로 걸려 있어,
    검사를 유스케이스가 손으로 부르지 않는다 — 경로가 늘어도 빠질 자리가 없다.
    """
    client = build_client()

    # 세션의 member_id 와 같은 대상 = 자기 자신
    response = client.delete(f"/api/v1/dashboard/users/{MEMBER_ID}")

    assert response.status_code == 403
    assert response.json()["code"] == "SELF_LOCKOUT_FORBIDDEN"
