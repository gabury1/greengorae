"""Member 엔티티가 스스로 답하는 판정들의 단위 테스트.

"이 회원을 쓸 수 있나"는 지금 세 이름으로 흩어져 있다 —
`member_service.ensure_invitation_member_allowed`(초대 수락 경로),
`membership_rules_service.ensure_member_connectable`(대시보드 경로),
`membership_helpers._fetch_member_connectable`(어댑터가 SQL로 직접).
셋 다 조건은 `status == "active" and withdrawn_at is None` 하나인데, 각자 알고 있었다.

그 조건을 엔티티로 되찾는다. 회원 자신의 필드만 보면 답이 나오므로 엔티티 몫이다
(같은 잣대로, "이 회원이 어느 매장 owner인가"는 Membership 을 봐야 알기에 도메인 서비스에 남는다).

엔티티는 **판정만 하고 던지지 않는다.** 같은 "쓸 수 없는 회원"인데 경로마다 응답 계약이
다르기 때문이다 — 초대 수락은 AUTH_MEMBER_NOT_ALLOWED(403), 대시보드는
DASHBOARD_USER_NOT_FOUND(404). 조건은 한곳으로 모으되 던지는 코드는 각 경로가 유지한다.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest
from pydantic import ValidationError

from app.common.error import AppException, MemberErrorCode
from app.core.domain.models.member.member import Member, MemberStatus, OauthProvider

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)
MEMBER_ID = UUID("018ff6f2-7b4a-7000-8d84-54c93f5b8a67")
LATER = NOW + timedelta(days=1)


def _member(
    *,
    status: str = "active",
    is_platform_admin: bool = False,
    withdrawn_at: datetime | None = None,
    email: str | None = None,
    phone: str | None = None,
) -> Member:
    """판정에 쓰이는 필드만 달리하고 나머지는 고정한 최소 회원."""
    return Member(
        id="018ff6f2-7b4a-7000-8d84-54c93f5b8a67",
        name="테스트 회원",
        oauth_provider="google",
        oauth_subject="google-subject-1",
        status=status,
        is_platform_admin=is_platform_admin,
        withdrawn_at=withdrawn_at,
        email=email,
        phone=phone,
        created_at=NOW,
        updated_at=NOW,
    )


class TestMemberStatus:
    """상태는 한 축이어야 한다 — 회원의 생애가 이 enum 하나로 표현된다.

    전에는 탈퇴가 enum에 없어서 `withdrawn_at` 필드로 새어나갔고, 그 탓에 "쓸 수 있는
    회원인가"를 물으려면 두 필드를 함께 봐야 했다. WITHDRAWN 을 상태로 승격해 축을 하나로 모은다.
    """

    def test_covers_whole_lifecycle(self):
        assert {s.value for s in MemberStatus} == {"active", "suspended", "withdrawn"}

    def test_is_str_enum_so_existing_string_comparisons_survive(self):
        # StrEnum 이라 기존 `status == "active"` 비교(30여 곳)가 그대로 산다 — 점진 교체가 가능하다.
        assert MemberStatus.ACTIVE == "active"

    def test_member_coerces_raw_db_string_into_enum(self):
        # 저장소가 넘기는 원시 문자열이 엔티티 경계에서 enum 으로 좁혀진다.
        assert _member(status="suspended").status is MemberStatus.SUSPENDED


class TestRegister:
    """새 회원을 세우는 길 — 저장소에서 복원하는 길과 갈라 둔다(Entity 부품 §8).

    복원은 기본 생성자가 진다(저장된 행을 그대로 되살린다). 신규 가입은 이 팩토리가 지는데,
    갈라두면 "가입 시점에 무엇이 반드시 있어야 하는가"가 시그니처로 드러난다.

    식별자와 시각은 인자로 받는다. 엔티티가 `uuid7()`·`now()`를 직접 부르면 부작용원이
    도메인에 박혀 테스트가 시각에 흔들린다 — 이 레포가 유스케이스에서 clock을 주입하는 것과 같은 이유다.
    """

    def test_new_member_starts_active_and_not_withdrawn(self):
        member = Member.register(
            id=MEMBER_ID,
            name="새 회원",
            oauth_provider="google",
            oauth_subject="google-subject-1",
            now=NOW,
        )
        assert member.status is MemberStatus.ACTIVE
        assert member.is_usable() is True
        assert member.withdrawn_at is None

    def test_stamps_both_timestamps_with_the_same_moment(self):
        member = Member.register(
            id=MEMBER_ID,
            name="새 회원",
            oauth_provider="google",
            oauth_subject="google-subject-1",
            now=NOW,
        )
        assert member.created_at == NOW
        assert member.updated_at == NOW

    def test_contact_is_optional_and_narrowed_when_given(self):
        member = Member.register(
            id=MEMBER_ID,
            name="새 회원",
            oauth_provider="google",
            oauth_subject="google-subject-1",
            now=NOW,
            email="  Owner@Example.COM ",
            phone="010-1234-5678",
        )
        assert member.email.value == "owner@example.com"
        assert member.phone.value == "01012345678"

    def test_new_member_is_not_platform_admin_by_default(self):
        # 관리자 승격은 가입이 아니라 별도 행위다 — 가입 경로가 권한을 줄 수 있으면 안 된다.
        member = Member.register(
            id=MEMBER_ID,
            name="새 회원",
            oauth_provider="google",
            oauth_subject="google-subject-1",
            now=NOW,
        )
        assert member.is_platform_admin is False


class TestStatusTransitions:
    """상태 전이 — "이 상태에서 저 상태로 갈 수 있나"가 엔티티의 판정이다(Entity 부품 §8).

    지금은 저장소가 `UPDATE members SET status=...` 한 줄로 상태를 바꾼다. 아무도 갈 수 있는
    전이인지 묻지 않아, 이미 탈퇴한 회원을 정지시키는 것도 그냥 통과한다. 그 판정을 여기 세운다.

    탈퇴는 편도다(Entity 부품 §7 — "되돌릴 수 없는 전이를 먼저 정한다"). 되돌리는 길을 두면
    탈퇴로 막아둔 것을 복구 경로로 우회하는 뒷문이 생긴다. 재가입이 실제로 필요해지면 그때
    명시적인 유스케이스로 만든다.
    """

    def test_active_can_be_suspended(self):
        member = _member()
        member.suspend(now=LATER)

        assert member.status is MemberStatus.SUSPENDED
        assert member.is_usable() is False
        assert member.updated_at == LATER

    def test_suspended_can_be_reinstated(self):
        member = _member(status="suspended")
        member.reinstate(now=LATER)

        assert member.status is MemberStatus.ACTIVE
        assert member.is_usable() is True
        assert member.updated_at == LATER

    def test_active_can_withdraw_and_stamps_the_moment(self):
        member = _member()
        member.withdraw(now=LATER)

        assert member.status is MemberStatus.WITHDRAWN
        assert member.withdrawn_at == LATER
        assert member.is_usable() is False

    def test_suspended_can_withdraw(self):
        # 정지된 채로도 관계를 끝낼 수 있어야 한다 — 풀어준 뒤에야 탈퇴되는 건 이상하다.
        member = _member(status="suspended")
        member.withdraw(now=LATER)

        assert member.status is MemberStatus.WITHDRAWN

    def test_withdrawn_is_a_dead_end(self):
        for action in ("suspend", "reinstate", "withdraw"):
            member = _member(status="withdrawn", withdrawn_at=NOW)
            with pytest.raises(AppException) as exc_info:
                getattr(member, action)(now=LATER)
            assert exc_info.value.error_code == MemberErrorCode.MEMBER_STATUS_TRANSITION_FORBIDDEN

    def test_repeating_the_same_transition_is_rejected(self):
        # 이미 그 상태면 전이가 아니다. 조용히 통과시키면 updated_at만 바뀌어 이력이 더러워진다.
        member = _member(status="suspended")
        with pytest.raises(AppException):
            member.suspend(now=LATER)

    def test_reinstating_an_active_member_is_rejected(self):
        member = _member()
        with pytest.raises(AppException):
            member.reinstate(now=LATER)


class TestRegisterPending:
    """관리자가 미리 만드는 계정 — 아직 소셜 로그인을 안 한 상태.

    `oauth_subject` 를 `pending:<정규화된 이메일>` 로 표시해 "인증 전"임을 나타낸다. 규약을
    엔티티가 쥐면 이메일이 바뀔 때 subject 를 어떻게 맞출지도 한 자리에서 답한다.

    ⚠️ 이 계정을 **만드는 경로는 이제 없다**(2026-07-28). `POST /dashboard/users` 를 닫으면서
    `Member.register_pending()` 도 걷어냈다 — 서비스는 회원을 만들어주지 않는다. 규약과
    판정만 남긴 이유는 프로덕션에 이미 만들어진 pending 관리자 1행이 남아 있고,
    `postgres_admin_auth_repository.bind_pending_dashboard_admin_by_email` 이 그 행을 첫
    로그인에 승격시키기 때문이다. 그 경로까지 정리되면 이 규약도 함께 사라진다.
    """

    @staticmethod
    def _pending(email: str) -> Member:
        # 만드는 팩토리가 사라졌으므로 규약을 직접 써서 세운다.
        return Member.register(
            id=MEMBER_ID,
            name="새 회원",
            oauth_provider=OauthProvider.GOOGLE,
            oauth_subject=Member.pending_subject_for(email),
            email=email,
            now=NOW,
        )

    def test_marks_subject_as_pending_with_normalized_email(self):
        member = self._pending("  Owner@Example.COM ")

        assert member.oauth_subject == "pending:owner@example.com"
        assert member.email.value == "owner@example.com"
        assert member.oauth_provider is OauthProvider.GOOGLE

    def test_starts_active_and_not_admin(self):
        member = self._pending("a@b.com")

        assert member.status is MemberStatus.ACTIVE
        assert member.is_platform_admin is False

    def test_recognizes_itself_as_pending(self):
        member = self._pending("a@b.com")
        assert member.is_oauth_pending() is True

    def test_completed_oauth_member_is_not_pending(self):
        # 실제 소셜 로그인을 마친 계정은 provider 가 준 subject 를 갖는다.
        assert _member().is_oauth_pending() is False

    def test_pending_subject_follows_email_change(self):
        """이메일을 고치면 subject 도 따라가야 한다 — 안 그러면 규약이 깨진다."""
        member = self._pending("a@b.com")
        member.change_profile(now=LATER, email="  New@Example.COM ")

        assert member.oauth_subject == "pending:new@example.com"

    def test_completed_member_keeps_subject_on_email_change(self):
        # 인증을 마친 계정의 subject 는 provider 가 정한 고유 id 라 이메일과 무관하다.
        member = _member()
        member.change_profile(now=LATER, email="new@example.com")

        assert member.oauth_subject == "google-subject-1"


class TestPlatformAdminRights:
    """관리자 권한 부여·회수 — 프로필 수정과 다른 행위다.

    `change_profile` 시그니처에 `is_platform_admin` 자리가 없는 것이 그 선언이었다.
    승격은 "회원 정보를 고치는 일"이 아니라 별도 결정이라 자기 메서드를 갖는다.
    """

    def test_grant_marks_platform_admin(self):
        member = _member()
        member.grant_platform_admin(now=LATER)

        assert member.is_platform_admin is True
        assert member.updated_at == LATER

    def test_revoke_clears_platform_admin(self):
        member = _member(is_platform_admin=True)
        member.revoke_platform_admin(now=LATER)

        assert member.is_platform_admin is False
        assert member.updated_at == LATER

    def test_granting_twice_is_rejected(self):
        # 이미 그 상태면 변경이 아니다 — updated_at 만 갱신돼 이력이 흐려진다.
        member = _member(is_platform_admin=True)
        with pytest.raises(AppException) as exc_info:
            member.grant_platform_admin(now=LATER)
        assert exc_info.value.error_code == MemberErrorCode.DASHBOARD_INVALID_USER_PAYLOAD

    def test_revoking_when_not_admin_is_rejected(self):
        member = _member()
        with pytest.raises(AppException):
            member.revoke_platform_admin(now=LATER)

    def test_withdrawn_member_cannot_be_granted(self):
        member = _member(status="withdrawn", withdrawn_at=NOW)
        with pytest.raises(AppException) as exc_info:
            member.grant_platform_admin(now=LATER)
        assert exc_info.value.error_code == MemberErrorCode.MEMBER_STATUS_TRANSITION_FORBIDDEN


class TestChangeProfile:
    """프로필 수정 — 무엇을 바꿀 수 있는지가 여기서 정해진다.

    지금은 저장소가 `fields: dict` 를 받아 화이트리스트로 거른다. 그 목록에 `status` 가 들어
    있어서, 프로필 수정 경로로 상태를 바꿀 수 있고 `withdrawn_at` 까지 거기서 따로 맞춘다 —
    `status="active"` 를 넣으면 `withdrawn_at = None` 이 되어 **탈퇴가 되돌려진다.**
    편도라고 정해둔 전이를 우회하는 뒷문이다.

    엔티티는 프로필만 받는다. 상태는 suspend/reinstate/withdraw 로만 간다.
    """

    def test_changes_given_fields_only(self):
        member = _member()
        member.change_profile(now=LATER, name="바뀐 이름")

        assert member.name == "바뀐 이름"
        assert member.email is None  # 안 넘긴 필드는 그대로
        assert member.updated_at == LATER

    def test_narrows_contact_values(self):
        member = _member()
        member.change_profile(now=LATER, email="  Owner@Example.COM ", phone="010-1234-5678")

        assert member.email.value == "owner@example.com"
        assert member.phone.value == "01012345678"

    def test_rejects_when_nothing_changes(self):
        # 값이 그대로면 전이가 아니다 — 통과시키면 updated_at만 바뀌어 "언제 바뀐 회원인가"가 흐려진다.
        member = _member()
        with pytest.raises(AppException) as exc_info:
            member.change_profile(now=LATER, name=member.name)
        assert exc_info.value.error_code == MemberErrorCode.DASHBOARD_INVALID_USER_PAYLOAD

    def test_rejects_empty_request(self):
        member = _member()
        with pytest.raises(AppException):
            member.change_profile(now=LATER)

    def test_same_value_in_different_formatting_is_not_a_change(self):
        """표기만 다른 같은 값은 변경이 아니다.

        들어온 문자열을 값객체로 감싸기 전에 비교하면 `str != Phone`이라 항상 "바뀌었다"가 된다.
        실제로는 아무것도 안 바뀌는데 updated_at만 갱신되므로, 엔티티 문턱에서 먼저 좁힌다.
        """
        member = _member(phone="010-1234-5678", email="owner@example.com")

        with pytest.raises(AppException):
            member.change_profile(now=LATER, phone="010-1234-5678")
        with pytest.raises(AppException):
            member.change_profile(now=LATER, phone="+82 10-1234-5678")
        with pytest.raises(AppException):
            member.change_profile(now=LATER, email="  Owner@Example.COM ")

    def test_rejects_invalid_value_before_comparing(self):
        # 값이 유효한지는 값객체가 판정한다 — 엔티티가 형식을 따로 알 필요가 없다.
        member = _member()
        with pytest.raises(ValidationError):
            member.change_profile(now=LATER, phone="010-ABCD-5678")

    def test_withdrawn_member_cannot_be_edited(self):
        member = _member(status="withdrawn", withdrawn_at=NOW)
        with pytest.raises(AppException) as exc_info:
            member.change_profile(now=LATER, name="바뀐 이름")
        assert exc_info.value.error_code == MemberErrorCode.MEMBER_STATUS_TRANSITION_FORBIDDEN

    def test_suspended_member_can_still_be_edited(self):
        # 정지는 관계가 유지된 채 문만 잠긴 것이다 — 연락처 정정까지 막을 이유는 없다.
        member = _member(status="suspended")
        member.change_profile(now=LATER, phone="010-9999-8888")

        assert member.phone.value == "01099998888"
        assert member.status is MemberStatus.SUSPENDED

    def test_cannot_touch_status_or_admin_flag(self):
        # 상태 전이와 권한 승격은 프로필 수정이 아니다 — 시그니처에 자리가 없어야 한다.
        member = _member()
        with pytest.raises(TypeError):
            member.change_profile(now=LATER, status="withdrawn")
        with pytest.raises(TypeError):
            member.change_profile(now=LATER, is_platform_admin=True)


class TestOauthProvider:
    """로그인 수단 목록의 단일 소유자.

    전에는 같은 목록이 네 곳에 손으로 적혀 있었고(도메인·ORM CHECK·포트 계약·요청/응답 DTO)
    실제로 갈렸다 — 도메인과 DB 는 naver 를 알고 포트·DTO 는 몰랐다. 이제 셋이 이 enum 을
    참조하고 ORM CHECK 도 여기서 파생된다.
    """

    def test_covers_only_providers_with_a_verifier(self):
        # 검증기가 구현된 것만 둔다. 목록에만 있고 검증 경로가 없으면 DB 는 받아주는데
        # 앱이 AUTH_PROVIDER_UNSUPPORTED 로 거부하는 값이 생긴다(naver 가 그랬다).
        assert {p.value for p in OauthProvider} == {"kakao", "google", "apple"}

    def test_is_str_enum_so_existing_string_comparisons_survive(self):
        assert OauthProvider.GOOGLE == "google"

    def test_member_coerces_raw_db_string_into_enum(self):
        assert _member().oauth_provider is OauthProvider.GOOGLE


class TestIsWithdrawn:
    def test_no_withdrawn_at_is_not_withdrawn(self):
        assert _member().is_withdrawn() is False

    def test_withdrawn_at_present_is_withdrawn(self):
        assert _member(withdrawn_at=NOW).is_withdrawn() is True


class TestIsUsable:
    def test_active_and_not_withdrawn_is_usable(self):
        assert _member().is_usable() is True

    def test_non_active_status_is_not_usable(self):
        assert _member(status="suspended").is_usable() is False

    def test_withdrawn_member_is_not_usable_even_if_status_active(self):
        # 탈퇴 처리가 status 를 안 바꾼 채 withdrawn_at 만 찍히는 경로가 있어, 둘을 함께 본다.
        assert _member(status="active", withdrawn_at=NOW).is_usable() is False

    def test_suspended_and_withdrawn_is_not_usable(self):
        assert _member(status="suspended", withdrawn_at=NOW).is_usable() is False
