"""Member 엔티티가 스스로 답하는 판정들의 단위 테스트.

"이 회원을 쓸 수 있나"는 전에 세 이름으로 흩어져 있었다 —
`member_service.ensure_invitation_member_allowed`(초대 수락 경로),
`membership_rules_service.ensure_member_connectable`(대시보드 경로),
`membership_helpers._fetch_member_connectable`(어댑터가 SQL로 직접).
셋 다 조건은 `status == "active" and withdrawn_at is None` 하나인데, 각자 알고 있었다.
첫째는 2026-08-06 에 걷혔다 — 유일한 호출부가 `Member.is_usable()` 을 직접 부르는
두 줄이 됐다(`RedeemStoreInvitationUsecase.execute` (4)).

그 조건을 엔티티로 되찾는다. 회원 자신의 필드만 보면 답이 나오므로 엔티티 몫이다
(같은 잣대로, "이 회원이 어느 매장 owner인가"는 Membership 을 봐야 알기에 도메인 서비스에 남는다).

엔티티는 **판정만 하고 던지지 않는다.** 같은 "쓸 수 없는 회원"인데 경로마다 응답 계약이
다르기 때문이다 — 초대 수락은 MEMBER_NOT_ALLOWED(403), 대시보드는
MEMBER_NOT_FOUND(404). 조건은 한곳으로 모으되 던지는 코드는 각 경로가 유지한다.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest
from pydantic import ValidationError

from app.common.error import AppException, MemberErrorCode
from app.core.domain.models.member.member import Email, Member, MemberStatus, OauthProvider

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
            name="새 회원",
            oauth_provider="google",
            oauth_subject="google-subject-1",
            now=NOW,
        )
        assert member.created_at == NOW
        assert member.updated_at == NOW

    def test_contact_is_optional_and_narrowed_when_given(self):
        member = Member.register(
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

    def test_withdrawn_is_a_dead_end(self):
        """탈퇴 상태에서는 어떤 전이도 안 된다.

        지금은 탈퇴로 *가는* 길이 없지만(`withdraw()` 를 걷었다, 2026-07-28) 이미 탈퇴한 행은
        DB 에 남을 수 있다. 그 행을 정지하거나 되살리려는 시도는 계속 막아야 한다.
        """
        for action in ("suspend", "reinstate"):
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


class TestPlatformAdminRights:
    """관리자 권한 부여·회수 — 프로필 수정과 다른 행위다.

    승격은 "회원 정보를 고치는 일"이 아니라 별도 결정이라 자기 메서드를 갖는다 —
    `change` 가 `is_platform_admin` 을 받아 이 메서드로 넘길 뿐, 판정은 여기에 있다.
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
        assert exc_info.value.error_code == MemberErrorCode.INVALID_MEMBER_PAYLOAD

    def test_revoking_when_not_admin_is_rejected(self):
        member = _member()
        with pytest.raises(AppException):
            member.revoke_platform_admin(now=LATER)

    def test_withdrawn_member_cannot_be_granted(self):
        member = _member(status="withdrawn", withdrawn_at=NOW)
        with pytest.raises(AppException) as exc_info:
            member.grant_platform_admin(now=LATER)
        assert exc_info.value.error_code == MemberErrorCode.MEMBER_STATUS_TRANSITION_FORBIDDEN


class TestChange:
    """수정 — 요청의 어느 키가 어느 행위인지가 여기서 정해진다.

    옛 판본은 저장소가 `fields: dict` 를 받아 화이트리스트로 걸렀고, 그 목록에 `status` 가
    들어 있어 프로필 수정 경로로 상태가 바뀌었다 — `status="active"` 를 넣으면
    `withdrawn_at = None` 이 되어 **탈퇴가 되돌려졌다.** 편도로 정한 전이의 뒷문이었다.

    지금은 `change` 가 유일한 진입점이고, 갈 수 있는 전이인지는 각 전이 메서드가 판정한다.
    """

    def test_changes_given_fields_only(self):
        member = _member()
        member.change(now=LATER, name="바뀐 이름")

        assert member.name == "바뀐 이름"
        assert member.email is None  # 안 넘긴 필드는 그대로
        assert member.updated_at == LATER

    def test_narrows_contact_values(self):
        member = _member()
        member.change(now=LATER, email="  Owner@Example.COM ")
        member.change_phone("010-1234-5678", now=LATER)

        assert member.email.value == "owner@example.com"
        assert member.phone.value == "01012345678"

    def test_the_email_limit_is_the_rfc_value_not_a_number_we_picked(self):
        """이메일 상한은 254 자다 — RFC 5321 이 정한 값이고 우리가 고른 값이 아니다.

        NOTE 이 테스트가 없으면 상한을 아무 값으로 바꿔도 초록이다. 형제 테스트
        (`test_every_email_the_dto_accepts_the_entity_can_hold`)는 채널과 값객체가
        **갈리지 않는가**를 재는데, 소유자가 하나가 된 뒤로는 상한을 바꿔도 둘이 함께
        움직여 갈라지지 않는다 — 그래서 값 자체는 여기서 못박는다(2026-08-04 뮤테이션에서
        254 를 320 으로 바꿔 보니 `0 failed` 였다).

        저장된 옛 값이 이걸 어길 가능성이 사실상 없는 것도 이 값이 표준이기 때문이다.
        우리가 정한 숫자라면 복원 경로가 터졌을 것이다.
        """
        assert Email.MAX_LENGTH == 254

        local = "a" * (254 - len("@example.com"))
        assert Email.model_validate(f"{local}@example.com").value.endswith("@example.com")
        with pytest.raises(ValidationError):
            Email.model_validate(f"a{local}@example.com")  # 255 자

    def test_the_signature_mirrors_the_fields_the_channel_can_send(self):
        """`change` 의 인자 = 요청이 보낼 수 있는 필드. 호출부가 `**fields` 로 언팩한다.

        전에는 "시그니처에 `phone` 이 없는 것이 곧 규칙"이었다 — `None` 이 "안 바꿈"과
        "비우기" 두 뜻을 겸하지 못하게 메서드를 갈라 뒀기 때문이다. 지금은 `change` 가 넷을
        다 받고 **표식(`_NOT_SENT`)** 이 그 둘을 가른다(2026-08-04).

        NOTE 그래서 갈리면 안 되는 짝이 생겼다 — 채널에만 있는 키는 `TypeError` 가 되어 500 이
        되고, 엔티티에만 있는 인자는 영영 안 불린다. 여기서 둘을 묶는다.
        """
        import inspect

        from app.core.adapters.inbound.dto.dashboard_request import UpdateDashboardMemberRequest

        accepted = set(inspect.signature(Member.change).parameters) - {"self", "now"}
        assert accepted == set(UpdateDashboardMemberRequest.model_fields)

    def test_no_op_when_nothing_changes(self):
        """값이 그대로면 조용한 no-op 이다 — 예외가 아니다(은수 결정, 2026-07-31).

        "보냈는데 값이 같다"는 오류가 아니라 정상 사용이고, 부분 PATCH 가 200 이어야
        한다. 다만 전이가 아니므로 `updated_at` 은 움직이지 않는다 — 움직이면
        "언제 바뀐 회원인가"가 흐려진다.
        """
        member = _member()
        before = member.updated_at

        member.change(now=LATER, name=member.name)

        assert member.updated_at == before

    def test_a_request_that_asks_for_nothing_is_rejected(self):
        """아무 키도 안 온 요청은 거절한다 — "보냈는데 값이 같다"와는 다른 일이다.

        후자는 정상 사용이라 조용한 no-op 이다(바로 위 두 테스트). 전자는 요청 자체가
        비어 있어 무엇을 해달라는지가 없다. 이 판정이 `change` 로 온 뒤(2026-08-04)
        엔티티가 지며, 전에는 응용 층(`member_mutations` 의 `touched`)에 있었다.
        """
        member = _member()

        with pytest.raises(AppException) as exc_info:
            member.change(now=LATER)

        assert exc_info.value.error_code == MemberErrorCode.INVALID_MEMBER_PAYLOAD

    def test_same_value_in_different_formatting_is_not_a_change(self):
        """표기만 다른 같은 값은 변경이 아니다.

        들어온 문자열을 값객체로 감싸기 전에 비교하면 `str != Phone`이라 항상 "바뀌었다"가 된다.
        실제로는 아무것도 안 바뀌는데 updated_at만 갱신되므로, 엔티티 문턱에서 먼저 좁힌다.
        무변경이 no-op 이 된 뒤에도 판정 자체는 그대로다 — `updated_at` 이 안 움직이는
        것으로 "변경으로 세지 않았다"를 잰다.
        """
        member = _member(phone="010-1234-5678", email="owner@example.com")
        before = member.updated_at

        member.change_phone("010-1234-5678", now=LATER)
        member.change_phone("+82 10-1234-5678", now=LATER)
        member.change(now=LATER, email="  Owner@Example.COM ")

        assert member.updated_at == before

    def test_rejects_invalid_value_before_comparing(self):
        # 값이 유효한지는 값객체가 판정한다 — 엔티티가 형식을 따로 알 필요가 없다.
        member = _member()
        with pytest.raises(ValidationError):
            member.change_phone("010-ABCD-5678", now=LATER)

    def test_withdrawn_member_cannot_be_edited(self):
        member = _member(status="withdrawn", withdrawn_at=NOW)
        with pytest.raises(AppException) as exc_info:
            member.change(now=LATER, name="바뀐 이름")
        assert exc_info.value.error_code == MemberErrorCode.MEMBER_STATUS_TRANSITION_FORBIDDEN

    def test_suspended_member_can_still_be_edited(self):
        # 정지는 관계가 유지된 채 문만 잠긴 것이다 — 연락처 정정까지 막을 이유는 없다.
        member = _member(status="suspended")
        member.change_phone("010-9999-8888", now=LATER)

        assert member.phone.value == "01099998888"
        assert member.status is MemberStatus.SUSPENDED

    def test_withdrawing_is_not_a_transition_anyone_can_ask_for(self):
        """`status="withdrawn"` 은 거절한다 — 걷어낸 `withdraw()` 의 뒷문이다.

        NOTE 전에는 이 문을 응용 층이 막았다. `member_mutation` 이 `"suspended"`·`"active"`
        두 값만 갈래로 두어 나머지가 아무 데도 못 가게 했고, 그래서 **막는 이유가 도메인
        밖에** 있었다. 지금은 `_transition_to` 가 target 을 보고 막는다(2026-08-04).
        """
        member = _member()

        with pytest.raises(AppException) as exc_info:
            member.change(now=LATER, status="withdrawn")

        assert exc_info.value.error_code == MemberErrorCode.MEMBER_STATUS_TRANSITION_FORBIDDEN
        assert member.status == "active"

    def test_an_unknown_status_word_is_refused(self):
        # `MemberStatus` 에 없는 말. 오늘은 DTO 의 Literal 이 먼저 막지만, 그 Literal 은
        # enum 파생이 아니라 손으로 베낀 값이라 갈릴 수 있다.
        member = _member()

        with pytest.raises(AppException) as exc_info:
            member.change(now=LATER, status="banned")

        assert exc_info.value.error_code == MemberErrorCode.INVALID_MEMBER_PAYLOAD


class TestChangePhone:
    """전화번호 — **비울 수 있는** 유일한 프로필 필드. `None` 은 "지움"이다.

    이름·이메일과 갈라 둔 이유는 `None` 의 뜻이 반대이기 때문이다(`Store.change_floor_area`·
    `Aircon.change_model` 과 같은 판례). 채널도 같은 계약을 말한다 —
    `UpdateDashboardMemberRequest.validate_partial` 의 비우기 금지 목록에 `phone` 만 없고,
    저장 컬럼 `members.phone` 도 nullable 이다.

    한 메서드에 몰면 `{"phone": null}` 이 거부도 반영도 아닌 조용한 no-op 이 된다 —
    전화번호가 안 지워지는데 200 이 나가고, 화면은 지운 줄 안다.
    """

    def test_sets_phone(self):
        member = _member()
        member.change_phone("010-1234-5678", now=LATER)

        assert member.phone.value == "01012345678"
        assert member.updated_at == LATER

    def test_clears_phone(self):
        member = _member(phone="010-1234-5678")
        member.change_phone(None, now=LATER)

        assert member.phone is None
        assert member.updated_at == LATER

    def test_blank_string_reads_as_clear(self):
        # FE 가 `trim() || null` 로 보내는 것과 뜻을 맞춘다 — 채널 DTO 도 ""를 None 으로 좁힌다.
        member = _member(phone="010-1234-5678")
        member.change_phone("   ", now=LATER)

        assert member.phone is None
        assert member.updated_at == LATER

    def test_same_value_is_a_silent_no_op(self):
        member = _member(phone="010-1234-5678")
        before = member.updated_at

        member.change_phone("010-1234-5678", now=LATER)

        assert member.phone.value == "01012345678"
        assert member.updated_at == before

    def test_clearing_an_already_empty_phone_is_a_no_op(self):
        # 이미 비어 있는데 또 비우는 `{"phone": null}` 도 200 이다(`Aircon.change_model` 과 같은 계약).
        member = _member()
        before = member.updated_at

        member.change_phone(None, now=LATER)

        assert member.phone is None
        assert member.updated_at == before

    def test_rejects_invalid_value(self):
        member = _member()
        with pytest.raises(ValidationError):
            member.change_phone("010-ABCD-5678", now=LATER)

    def test_withdrawn_member_cannot_be_edited(self):
        # 탈퇴 회원 보호는 이름·이메일 수정과 같은 문턱을 쓴다 — 갈라진 메서드가 규칙만
        # 흘리면 그쪽이 뒷문이 된다.
        member = _member(status="withdrawn", withdrawn_at=NOW, phone="010-1234-5678")
        with pytest.raises(AppException) as exc_info:
            member.change_phone(None, now=LATER)
        assert exc_info.value.error_code == MemberErrorCode.MEMBER_STATUS_TRANSITION_FORBIDDEN
        assert member.phone.value == "01012345678"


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
